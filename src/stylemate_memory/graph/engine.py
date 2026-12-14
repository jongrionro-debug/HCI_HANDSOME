"""LangGraph StateGraph for the intent loop (ADR 0013 decisions 1-3).

parse_turn -> update_intent -> propose_hypotheses -> route ->
(ask_clarify | retrieve -> plan_probe) -> compose_turn -> wait_user (interrupt) -> parse_turn ...

Only flow control lives here. Storage, model transport and catalog reads go
through a ``bridge`` supplied by ConsumerService, so the existing store keeps
confirmation, consent and deletion. Every store write uses a batch ID derived
from the user's command ID, so a node re-run after a crash is idempotent.
Nodes never raise for model/provider faults: they record a pending
interpretation and still reach the interrupt.
"""

from __future__ import annotations

import os
import re
from statistics import median
from copy import deepcopy
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, TypedDict

from ..errors import StyleMateError
from ..model_io import FakeModelGateway
from . import agent as ag
from . import baseline
from . import conditions
from . import grid as grid_plan
from . import intent as it
from . import memory as mem
from . import questions
from . import scoring
from . import dialogue
from . import conversation
from . import degree
from . import preferences
from . import panel as understanding
from . import structured
from . import study
from . import vibe
from . import talk as free_talk
from . import when
from .clarify import CLARIFY_INSTRUCTIONS, clarify_payload, clarify_schema, validate_clarify
from .hypotheses import (HYPOTHESIS_INSTRUCTIONS, NON_HYPOTHESIS_AXES, build_hypothesis_payload, hypothesis_schema,
                         refresh_selection, validate_hypotheses)
from .labels import value_label

WHEN_RULE = ("`when` (final app only) = today in Korea and the dates/seasons the user's time words point to, counted "
             "by code. If the user names a time (\"다음주\", \"3월 초\") and no season, add a situation key=season with "
             "value = that hint's season, raw = quote = the time words.")
from .parse import PARSE_INSTRUCTIONS, build_payload, parse_schema_v2, to_v1_extraction, validate_parse_v2


def graph_available() -> bool:
    try:
        import langgraph  # noqa: F401
        from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: F401
    except ImportError:
        return False
    return True


_UNSET: Any = object()


class GraphState(TypedDict):
    intent: dict[str, Any]
    event: dict[str, Any] | None


class GraphEngine:
    def __init__(self, bridge: Any, checkpoint_path: str | Path) -> None:
        if not graph_available():
            raise StyleMateError("unsupported_contract", "graph 엔진에는 선택 의존성 graph(langgraph)가 필요합니다. pip install -e '.[graph]'로 설치하거나 --engine legacy로 실행해 주세요.")
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import END, START, StateGraph

        self.bridge = bridge
        # Phase 4 (ADR 0026): SigLIP2 image vectors (STYLEMATE_IMAGE_EMBEDDINGS); None = PI facts only.
        # Loaded on first use, and only for a request whose condition may use SigLIP (ADR 0030: B never does).
        self._vision: Any = _UNSET
        self._hooks: tuple[Any, dict[str, Any]] = (None, {})
        # Only turns serialize on this lock. Reads and deletes go through the
        # saver's own lock: they run on the DB thread, which a running turn
        # may be waiting on (bridge calls), so they must never wait for a turn.
        self._lock = threading.Lock()
        self._forgotten: set[str] = set()
        self._conn = sqlite3.connect(str(checkpoint_path), check_same_thread=False)
        self.saver = SqliteSaver(self._conn)
        # ADR 0015: end-summary proposals and profile drafts per request, erased with the request.
        self._summary_lock = threading.Lock()
        with self._summary_lock:
            self._conn.execute("CREATE TABLE IF NOT EXISTS lumi_summaries (request_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL)")
            # Chat rewind (ADR 0023 결정 10): the intent as it was just before each user input, erased with the request.
            self._conn.execute("CREATE TABLE IF NOT EXISTS lumi_snapshots (request_id TEXT NOT NULL, entry_id TEXT NOT NULL, "
                               "payload_json TEXT NOT NULL, PRIMARY KEY (request_id, entry_id))")
            # Final LUMI natural replies (graph/reply.py): the sentence written after a turn, per chat entry.
            self._conn.execute("CREATE TABLE IF NOT EXISTS lumi_replies (request_id TEXT NOT NULL, entry_id TEXT NOT NULL, "
                               "status TEXT NOT NULL, text TEXT, PRIMARY KEY (request_id, entry_id))")
            # Final LUMI free talk: a question answered without new cards, shown after the entry it followed.
            self._conn.execute("CREATE TABLE IF NOT EXISTS lumi_talk (request_id TEXT NOT NULL, seq INTEGER NOT NULL, "
                               "after_id TEXT, role TEXT NOT NULL, text TEXT NOT NULL, suggest TEXT, "
                               "PRIMARY KEY (request_id, seq))")
            self._conn.commit()
        g = StateGraph(GraphState)
        for name in ("parse_turn", "update_intent", "propose_hypotheses", "ask_clarify", "retrieve",
                     "plan_probe", "compose_turn", "wait_user"):
            g.add_node(name, getattr(self, "_" + name))
        g.add_edge(START, "parse_turn")
        g.add_edge("parse_turn", "update_intent")
        g.add_edge("update_intent", "propose_hypotheses")
        g.add_conditional_edges("propose_hypotheses", self._route,
                                {"ask_clarify": "ask_clarify", "retrieve": "retrieve", "hold": "compose_turn"})
        g.add_edge("ask_clarify", "compose_turn")
        g.add_edge("retrieve", "plan_probe")
        g.add_edge("plan_probe", "compose_turn")
        g.add_edge("compose_turn", "wait_user")
        g.add_edge("wait_user", "parse_turn")
        self.app = g.compile(checkpointer=self.saver)
        self._end = END

    def close(self) -> None:
        self._conn.close()

    @property
    def vision(self) -> Any:
        if self._vision is _UNSET:
            from . import vision as vision_mod
            self._vision = vision_mod.load()
        return self._vision

    @vision.setter
    def vision(self, value: Any) -> None:
        self._vision = value

    def _ranker(self, intent: dict[str, Any]) -> Any:
        """The vision index that picks representative photos for questions, or None (B, L1, or no text encoder)."""
        try:
            v = self.vision_for(intent)
        except Exception:
            return None
        return v if v is not None and getattr(v, "_encode", None) is not None else None

    def vision_for(self, intent: dict[str, Any]) -> Any:
        """SigLIP vectors for this request, or None when its condition must not load or call them."""
        return self.vision if conditions.profile(it.condition(intent)).vision else None

    @staticmethod
    def _config(request_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": request_id}, "recursion_limit": 40}

    # ---- public API -------------------------------------------------------
    def run_turn(self, request_id: str, targets: list[dict[str, Any]], event: dict[str, Any]) -> dict[str, Any]:
        from langgraph.types import Command
        config = self._config(request_id)
        with self._lock:
            snapshot = self.app.get_state(config)
            if not snapshot.values:
                intent = it.new_intent(request_id, deepcopy(targets))
                if (event.get("start") or {}).get("condition") in it.CONDITIONS:
                    # known before the first node runs, so a state read during that turn already sees the condition
                    intent["condition"] = event["start"]["condition"]
                self.app.invoke({"intent": intent, "event": event}, config)
            else:
                previous = snapshot.values.get('intent') or {}
                if it.condition(previous) and previous.get('study_design') != conditions.DESIGN_VERSION:
                    raise StyleMateError('context_blocked', '연구 설계가 바뀌었어요. 새 대화를 시작해 주세요.')
                if snapshot.next and snapshot.next != ("wait_user",):
                    # A turn stopped mid-way (crash). Finish it first; store
                    # batches are idempotent, so re-running is safe.
                    self.app.invoke(None, config)
                self.app.invoke(Command(resume=event), config)
            intent = deepcopy(self.app.get_state(config).values["intent"])
            if request_id in self._forgotten:  # deleted while this turn ran
                self.saver.delete_thread(request_id)
            return intent

    def intent(self, request_id: str) -> dict[str, Any] | None:
        if request_id in self._forgotten:
            return None
        values = self.app.get_state(self._config(request_id)).values
        return deepcopy(values["intent"]) if values else None

    def forget(self, request_id: str) -> None:
        self._forgotten.add(request_id)
        self.saver.delete_thread(request_id)
        self.put_summary(request_id, None)
        with self._summary_lock, self.saver.lock:
            self._conn.execute("DELETE FROM lumi_snapshots WHERE request_id=?", (request_id,))
            self._conn.execute("DELETE FROM lumi_replies WHERE request_id=?", (request_id,))
            self._conn.execute("DELETE FROM lumi_talk WHERE request_id=?", (request_id,))
            self._conn.commit()

    def _put_snapshot(self, request_id: str, entry_id: str, intent: dict[str, Any]) -> None:
        with self._summary_lock, self.saver.lock:
            self._conn.execute("INSERT OR REPLACE INTO lumi_snapshots VALUES (?,?,?)",
                               (request_id, entry_id, json.dumps(intent, ensure_ascii=False)))
            self._conn.commit()

    def _get_snapshot(self, request_id: str, entry_id: str) -> dict[str, Any] | None:
        with self._summary_lock, self.saver.lock:
            row = self._conn.execute("SELECT payload_json FROM lumi_snapshots WHERE request_id=? AND entry_id=?",
                                     (request_id, entry_id)).fetchone()
        return json.loads(row[0]) if row else None

    def snapshot_ids(self, request_id: str) -> set[str]:
        """User bubbles the chat can go back to."""
        if request_id in self._forgotten:
            return set()
        with self._summary_lock, self.saver.lock:
            rows = self._conn.execute("SELECT entry_id FROM lumi_snapshots WHERE request_id=?", (request_id,)).fetchall()
        return {r[0] for r in rows}

    def summary(self, request_id: str) -> dict[str, Any] | None:
        if request_id in self._forgotten:
            return None
        with self._summary_lock, self.saver.lock:
            row = self._conn.execute("SELECT payload_json FROM lumi_summaries WHERE request_id=?", (request_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def replies(self, request_id: str) -> dict[str, dict[str, Any]]:
        if request_id in self._forgotten:
            return {}
        with self._summary_lock, self.saver.lock:
            rows = self._conn.execute("SELECT entry_id, status, text FROM lumi_replies WHERE request_id=?", (request_id,)).fetchall()
        return {entry: {"status": status, "text": text} for entry, status, text in rows}

    def put_reply(self, request_id: str, entry_id: str, status: str, text: str | None = None) -> None:
        with self._summary_lock, self.saver.lock:
            self._conn.execute("INSERT OR REPLACE INTO lumi_replies VALUES (?,?,?,?)", (request_id, entry_id, status, text))
            self._conn.commit()

    def talks(self, request_id: str) -> list[dict[str, Any]]:
        if request_id in self._forgotten:
            return []
        with self._summary_lock, self.saver.lock:
            rows = self._conn.execute("SELECT seq, after_id, role, text, suggest FROM lumi_talk WHERE request_id=? ORDER BY seq",
                                      (request_id,)).fetchall()
        return [{"seq": seq, "after_id": after, "role": role, "text": text, "suggest": suggest} for seq, after, role, text, suggest in rows]

    def put_talk(self, request_id: str, after_id: str | None, pairs: list[tuple[str, str, str | None]]) -> None:
        with self._summary_lock, self.saver.lock:
            seq = self._conn.execute("SELECT COALESCE(MAX(seq), 0) FROM lumi_talk WHERE request_id=?", (request_id,)).fetchone()[0]
            for role, text, suggest in pairs:
                seq += 1
                self._conn.execute("INSERT INTO lumi_talk VALUES (?,?,?,?,?,?)", (request_id, seq, after_id, role, text, suggest))
            self._conn.commit()

    def put_summary(self, request_id: str, payload: dict[str, Any] | None) -> None:
        with self._summary_lock, self.saver.lock:
            if payload is None:
                self._conn.execute("DELETE FROM lumi_summaries WHERE request_id=?", (request_id,))
            else:
                self._conn.execute("INSERT OR REPLACE INTO lumi_summaries VALUES (?,?)",
                                   (request_id, json.dumps(payload, ensure_ascii=False, sort_keys=True)))
            self._conn.commit()

    # ---- model calls (ADR 0022: every call is counted and timed in the decision log) -----------------------
    def _agent_on(self) -> bool:
        """The single-call agent runs for real providers. Fake/scripted gateways keep parse_turn and the rule
        choice unless they opt in with ``agent = True`` (tests)."""
        gateway = getattr(self.bridge.s, "gateway", None)
        flag = getattr(gateway, "agent", None)
        if flag is not None:
            return bool(flag)
        return gateway is not None and not isinstance(gateway, FakeModelGateway)

    def _call(self, intent: dict[str, Any], kind: str, instructions: str, payload: dict[str, Any],
              schema: dict[str, Any], images: list[dict[str, str]] | None = None, deterministic: bool = False) -> Any:
        started = time.monotonic()
        entry = {"turn": intent["turn"], "event": "llm_call", "kind": kind, "ok": False}
        try:
            result = (self.bridge.complete(instructions, payload, schema, images) if images
                      else self.bridge.complete(instructions, payload, schema, deterministic=True) if deterministic
                      else self.bridge.complete(instructions, payload, schema))
            entry["ok"] = True
            return result
        except StyleMateError as error:
            entry["error"] = error.code
            raise
        except Exception:
            entry["error"] = "provider_error"
            raise
        finally:
            entry["ms"] = int((time.monotonic() - started) * 1000)
            questions.log(intent, entry)

    def _question_inputs(self, intent: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]], list[dict[str, Any]], str]:
        scope = it.scope_of(intent)
        products = self._products(intent)
        pools = {t["target_id"]: grid_plan.eligible(products, t["target_id"], intent, scope)[0] for t in intent["targets"]}
        fixed = it.fixed_axes(intent)
        for pin in intent["pinned"]:
            target_id, _, axis, _ = scoring.split_key(pin["key"])
            fixed.setdefault(target_id, []).append(axis)
        return pools, fixed, products, scope

    # ---- nodes ------------------------------------------------------------
    def _products(self, intent: dict[str, Any]) -> list[dict[str, Any]]:
        return self.bridge.products(raw=True) if it.condition(intent) == "B" else self.bridge.products()

    def _parse_turn(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        event = state["event"] or {"type": "explore", "command_id": None}
        intent["event"] = {k: event.get(k) for k in ("type", "command_id", "action")}
        intent["turn_text"] = str(event.get("chat_text") or event.get("text") or "")[:400]  # ④ variety wording
        intent["pending_error"] = None
        intent["route_question"] = None
        intent["notices"] = []  # this turn's result sentences (code templates, ADR 0022)
        intent["agent_turn"] = False
        intent.pop("interaction_only", None)
        intent.pop("agent_ask", None)
        intent.pop("critique_note", None)
        intent.pop("impression_note", None)
        intent.pop("focus_note", None)
        intent["chat_fresh"] = False
        intent.pop("rewind", None)
        if event.get("command_id") and event["command_id"] in intent["processed"]:
            return {"intent": intent}
        if event["type"] == "adjust" and event.get("action") == "rewind":
            return {"intent": self._rewind(intent, event)}
        if (event.get("command_id") and event["type"] in ("feedback", "answer") and not event.get("start")
                and grid_plan.ui_mode() == "chat"):
            # The state before this input: going back to this bubble restores it (its own bubble id below).
            self._put_snapshot(intent["request_id"], f"u-{event['command_id']}", state["intent"])
        # Chat transcript (Phase 3): this turn's user side, kept in the checkpoint and erased with the request.
        intent["chat_fresh"] = True
        intent["chat_in"] = {"text": event["chat_text"][:4000]} if isinstance(event.get("chat_text"), str) and event["chat_text"].strip() else {}
        intent["trigger"] = {}  # reactive question triggers live for one turn (3-mapping 9절)
        self._note_hints(intent, event)
        # The shortlist grid is (re)drawn on "후보함에서 고르기" and on a removal made while comparing.
        intent["compare_focus"] = event.get("key") if event["type"] == "adjust" and event.get("action") == "shortlist_compare" else None
        intent["compare_mode"] = event["type"] == "adjust" and (event.get("action") == "shortlist_compare" or (
            event.get("action") == "shortlist_remove" and bool((intent["last_grid"] or {}).get("compare"))))
        if event.get("start") and not intent.get("started"):
            self._start(intent, event["start"])
        if not (event['type']=='adjust' and event.get('action')=='panel_cancel'):
            understanding.settle_legacy_draft(intent, self.bridge.registry)
        if structured.on(intent):
            dialogue.repair_mappings(intent, self.bridge.registry.describe()['product_information'])
        intent['browse_more'] = event['type'] == 'explore' and not event.get('start') and it.condition(intent) in conditions.RESEARCH
        if intent['browse_more']:
            # A page request carries no new preference evidence. Keep the existing search and skip inference.
            if intent.get('ask'):
                self._chat_mark(intent, intent['ask']['question_id'], {'choice': 'closed'})
            intent['ask'] = intent['route_question'] = None
            intent.pop('dialogue_issue', None)
            if it.condition(intent) == 'B':
                self._interpret_baseline(intent, event)
            if event.get('command_id'):
                intent['processed'] = (intent['processed'] + [event['command_id']])[-200:]
            questions.log(intent, {'turn': intent['turn'], 'event': 'browse_continue'})
            return {'intent': intent}
        scope = it.scope_of(intent)
        last = intent["last_grid"]
        graded = event["type"] == "feedback" and event.get("grid") and last and event["grid"]["set_id"] == last["set_id"]
        if event["type"] == "save":
            cards = (last or {}).get("cards", [])
            if event.get('product_ids'):
                cards = [p for p in self._products(intent) if p['product_id'] in event['product_ids']]
            saved_before = deepcopy(intent.get("shortlist", []))
            before = {s["product_id"] for s in saved_before}
            # Storage does not produce preference observations, pick history, model calls or another screen.
            chosen = cards if event.get('product_ids') else [c for c in cards if c["candidate_id"] in event["candidate_ids"]]
            if event.get('product_ids'):
                ids = set(event['product_ids'])
                if event.get('remove'):
                    intent['shortlist'] = [item for item in saved_before if item['product_id'] not in ids]
                else:
                    before_ids = {item['product_id'] for item in saved_before}
                    intent['shortlist'] = saved_before + [{k:p.get(k) for k in ('product_id','target_id','image_id','image_version')}
                        | {'turn':intent['turn'],'storage_only':True} for p in chosen if p['product_id'] not in before_ids]
                intent['chat_fresh'] = False
                intent['processed'] = (intent['processed'] + [event['command_id']])[-200:]
                return {'intent':intent}
            history = deepcopy(intent.get("pick_history", []))
            self._note_picks(intent, cards, set(event["candidate_ids"]))
            intent["pick_history"] = history
            intent["shortlist"] = list({s["product_id"]: s for s in saved_before + intent["shortlist"]}.values())
            for item in intent.get("shortlist", []):
                if item["product_id"] not in before:
                    item["storage_only"] = True
            intent["chat_fresh"] = False
            if event.get("command_id"):
                intent["processed"] = (intent["processed"] + [event["command_id"]])[-200:]
            return {"intent": intent}
        dialogue.begin(intent, event, self._products(intent),
                       self.bridge.registry.describe()["product_information"] if structured.on(intent) else None)
        if structured.on(intent) and (event.get("grid") or {}).get("references"):
            ids = (intent.get("refinement") or {}).get("product_ids", [])
            self._guess_style(intent, [c for c in (last or {}).get("cards", []) if c["product_id"] in ids])
        if graded and structured.on(intent):
            self._structured_feedback(intent, event["grid"], last)
        elif graded:
            signal = event["grid"]
            cards = last["cards"]
            selected = set(signal["selected"])
            by_id = {c["candidate_id"]: c for c in cards}
            liked = signal.get("liked") or {}
            intent["all_bad"] = bool(signal["all_bad"])
            compare = bool(last.get("compare"))  # the shortlist comparison grid is not a probe
            extra = {t["target_id"]: mem.prior_values(intent, t["target_id"]) for t in intent["targets"]}
            before = {k: dict(v) for k, v in intent["scores"].items()}
            contrast = it.asks(intent)  # ADR 0025 B: a pick only fills the shortlist, no image-contrast credit
            changed = ([] if signal["all_bad"] or compare or not contrast
                       else scoring.attribute_grid(intent, cards, selected, scope, extra))
            if not compare:
                self._note_picks(intent, cards, selected)
                if vibe.enabled(intent) and self.vision is not None and grid_plan.ui_mode() == "chat":
                    vibe.note_passes(intent, cards, selected, bool(signal["all_bad"]))  # proposed ADR 0027
                if grid_plan.ui_mode() == "chat" and not signal["all_bad"] and contrast:
                    self._describe_selection(intent, [c for c in cards if c["candidate_id"] in selected and c["slot"] != "kept"])
                intent["chat_in"]["picks"] = [c["product_id"] for c in cards if c["candidate_id"] in selected and c["slot"] != "kept"]
                intent["chat_in"]["all_bad"] = bool(signal["all_bad"])
                fresh = [c for c in cards if c["candidate_id"] in selected and c["slot"] != "kept"]
                if len(fresh) >= 2 and not signal["all_bad"]:
                    target = fresh[0]["target_id"]
                    same = [c for c in fresh if c["target_id"] == target]
                    intent["trigger"]["selection"] = {"target_id": target, "product_ids": [c["product_id"] for c in same],
                                                      "chosen": [c["facts"] for c in same],
                                                      "shown": [c["facts"] for c in cards if c["target_id"] == target]}
                elif len(fresh) == 1:
                    intent["trigger"]["base"] = {"target_id": fresh[0]["target_id"], "product_id": fresh[0]["product_id"],
                                                 "reason": "single_pick"}
            for candidate_id, axes in sorted(liked.items()):
                for axis in axes:  # "이 상품의 이 점이 좋았어요": credit only that card's axis
                    scoring.apply_reason_axis(intent, cards, {candidate_id}, axis, scope)
            mem.note_contra(intent, before, scope, intent["turn"])
            mem.note_novel_pick(intent, cards, selected, intent["turn"])
            scoring.apply_dislikes(intent, [by_id[c]["product_id"] for c in signal["dislikes"] if c in by_id], intent["turn"])
            self._note_similar(intent, signal, by_id)
            intent["kept"] = [{"product_id": c["product_id"], "target_id": c["target_id"]}
                              for c in cards if c["candidate_id"] in selected][:grid_plan.max_kept()]
            intent["reason_prompt"] = None
            intent["clarify"] = None
            # Chat (2026-12-01): no "어떤 점이 좋았어요?" (one model call per pick); the contrast and the
            # shared-value chips carry the reason. The grid screen keeps F4.
            if (selected and not changed and not liked and not signal["all_bad"] and not compare and contrast
                    and grid_plan.ui_mode() != "chat"):
                axes = self._differing_axes(cards, selected)
                if axes:
                    intent["reason_prompt"] = {"set_id": last["set_id"], "selected": sorted(selected), "axes": axes,
                                               # the picked cards themselves: the next set replaces last_grid before the answer
                                               "cards": [deepcopy(c) for c in cards if c["candidate_id"] in selected]}
                    intent["clarify"] = self._clarify(intent, cards, selected, axes)
        elif event["type"] == "adjust":
            self._adjust(intent, event, scope)
        elif event["type"] == "answer":
            self._answer(intent, event, scope)
        if event.get("novel_hint") and grid_plan.ui_mode() != "chat":  # "평소와 다르게" needs a remembered taste
            mem.ask_novelty(intent)
        if it.condition(intent) in conditions.RESEARCH:
            request_action = conversation.prepare(intent,event,self._products(intent))
            if request_action['action'] in ('explain','compare','shortlist_summary','clarify') and event.get('chat_text'):
                self._conversation_reply(intent,event)
                if event.get('command_id'):intent['processed']=(intent['processed']+[event['command_id']])[-200:]
                return {'intent':intent}
        open_question = intent.get("ask")
        if event.get("feedback_ref") and intent.get("ask") and (event.get("hints") or {}).get("text_len"):
            self._text_answer(intent, event)
        else:
            open_question = None
        if it.condition(intent) == "B":
            self._interpret_baseline(intent, event)
        elif event.get("feedback_ref"):
            if self._agent_on():
                self._interpret_agent(intent, event, open_question)
            else:
                self._interpret(intent, event)
            if intent["questions"] and event.get("answers_question"):
                intent["questions"].pop(0)
        if structured.on(intent) and event["type"] == "answer":
            dialogue.finish(intent)
        if event.get("command_id"):
            intent["processed"] = (intent["processed"] + [event["command_id"]])[-200:]
        return {"intent": intent}

    def _conversation_reply(self, intent, event):
        from ..model_io import _object, _string
        payload=conversation.reply_payload(intent,event,self._products(intent))
        message=intent['conversation_action'].get('message')
        if not message:
            try:
                photos=[]
                if it.condition(intent)=='B':
                    ids=set(payload['action']['product_ids'])
                    photos=[baseline.photo(p,self.bridge.product_photo) for p in self._products(intent) if p['product_id'] in ids][:8]
                app=os.environ.get('LUMI_APP','off').strip().casefold()=='on' and it.condition(intent)=='L2'
                result=self._call(intent,'conversation',conversation.APP_REPLY_INSTRUCTIONS if app else conversation.REPLY_INSTRUCTIONS,
                                  payload,_object({'message':_string(2200)}),photos)
                message=result.get('message') if isinstance(result,dict) else None
            except Exception:
                message=None
            if not isinstance(message,str) or not message.strip() or len(message)>2200:
                message=conversation.fallback_reply(payload)
        if event.get('feedback_ref'):
            self.bridge.record_extraction(intent['request_id'],event['command_id'],event['feedback_ref'],{'candidates':[],'questions':[]},None)
        intent['interaction_only']=True
        intent['notices']=[{'kind':'say','text':message}]
        questions.log(intent,{'event':'conversation_action','turn':intent['turn'],**intent['conversation_action']})

    @staticmethod
    def _note_similar(intent: dict[str, Any], signal: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> None:
        """"비슷한 옷 보기": the checked cards become the next screen's reference (not picks, not preferences)."""
        raw = signal.get("similar")
        ids = [raw] if isinstance(raw, str) else list(raw or [])
        group = [by_id[c] for c in ids if c in by_id]
        group = [c for c in group if c["target_id"] == group[0]["target_id"]] if group else []
        anchor_keys = ("product_id", "target_id", "facts", "v3")
        intent["anchor"] = {k: group[0].get(k) for k in anchor_keys} if group else None
        if group and len(group) > 1:
            intent["anchor"]["group"] = [{k: c.get(k) for k in anchor_keys} for c in group]
        if group and grid_plan.ui_mode() == "chat":
            intent["anchor"]["strong"] = True  # "비슷한 옷 보기": the whole screen follows these cards
            intent["chat_in"]["similar"] = [c["product_id"] for c in group]

    def _structured_feedback(self, intent: dict[str, Any], signal: dict[str, Any], last: dict[str, Any]) -> None:
        """ADR 0030 L1/L2: a submitted screen is an observation. No score, exposure count or miss streak changes."""
        cards = last["cards"]
        selected = set(signal["selected"])
        by_id = {c["candidate_id"]: c for c in cards}
        intent["all_bad"] = bool(signal["all_bad"])
        if not last.get("compare"):  # the shortlist comparison screen is not a recommendation screen
            self._note_picks(intent, cards, selected)
            fresh = [c for c in cards if c["candidate_id"] in selected and c["slot"] != "kept"]
            intent["chat_in"]["picks"] = [c["product_id"] for c in fresh]
            intent["chat_in"]["all_bad"] = bool(signal["all_bad"])
            structured.note_feedback(intent, cards, fresh, bool(signal["all_bad"]),
                                     [by_id[c]["product_id"] for c in signal["dislikes"] if c in by_id],
                                     signal.get("liked") or {})
            if not signal["all_bad"]:
                self._guess_style(intent, fresh)  # L1/L2 shared visual core
        self._note_similar(intent, signal, by_id)
        if intent["anchor"]:
            from . import preferences
            preferences.observe(preferences.ensure(intent), "similar_ref", target_id=intent["anchor"]["target_id"],
                                product_ids=[m["product_id"] for m in intent["anchor"].get("group") or [intent["anchor"]]],
                                turn=intent["turn"])
        intent["kept"] = [{"product_id": c["product_id"], "target_id": c["target_id"]}
                          for c in cards if c["candidate_id"] in selected][:grid_plan.max_kept()]
        intent["reason_prompt"] = None
        intent["clarify"] = None

    def _interpret_baseline(self, intent: dict[str, Any], event: dict[str, Any]) -> None:
        """ADR 0030 B: the model searches, inspects actual photos and selects recommendations."""
        if intent.get('compare_mode') or event['type'] == 'adjust':
            return
        error, result = None, None
        try:
            result = baseline.run(intent, event, self._products(intent),
                lambda instructions, data, schema, images: self._call(intent, 'baseline_agent', instructions, data, schema, images),
                self.bridge.product_photo, lambda entry: questions.log(intent, {'turn': intent['turn'], **entry}))
        except StyleMateError as exc:
            error = exc
        except Exception:
            error = StyleMateError('provider_error')
        if event.get('feedback_ref'):
            try:
                self.bridge.record_extraction(intent['request_id'], event['command_id'], event['feedback_ref'],
                                              {'candidates': [], 'questions': []} if error is None else None, error)
            except StyleMateError as exc:
                intent['pending_error'], intent['outcome'] = exc.code, 'stale'
                return
        if error is not None:
            intent['pending_error'] = error.code
            return
        intent['baseline'] = result
        if intent.get('refinement'):
            intent['notices'].append({'kind':'basis','text':dialogue.basis_label(intent)})
        if result['message']:
            intent['notices'].append({'kind': 'say', 'text': result['message']})
        if result['question']:
            intent['notices'].append({'kind': 'say', 'text': result['question']})
            questions.log(intent, {'turn': intent['turn'], 'event': 'baseline_question', 'text': result['question']})
        questions.log(intent, {'turn': intent['turn'], 'event': 'baseline_recommend',
                               'product_ids': [r['product_id'] for r in result['recommendations']]})

    # Kept across a rewind: counters that must keep growing (round numbers, command dedupe) and research logs.
    REWIND_KEEP = ("turn", "processed", "question_log", "warnings", "seen_products", "study_log", "browse_seen")

    def _rewind(self, intent: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
        """Go back to just before a user bubble: everything the user did from there on is dropped, and the
        screen of that moment (its cards, its open question) comes back to be answered again."""
        saved = self._get_snapshot(intent["request_id"], event.get("key") or "")
        if saved is None or not saved.get("last_grid"):
            intent["rewind_failed"] = True
            return intent
        restored = deepcopy(saved) | {k: deepcopy(intent[k]) for k in self.REWIND_KEEP if k in intent}
        restored["event"] = intent["event"]
        restored.update({"pending_error": None, "route_question": None, "notices": [], "agent_turn": False,
                         "chat_fresh": False, "compare_mode": False, "rewind": True, "panel_dirty": False})
        restored["processed"] = (restored["processed"] + [event["command_id"]])[-200:] if event.get("command_id") else restored["processed"]
        questions.log(restored, {"turn": restored["turn"], "event": "rewind", "to": event.get("key")})
        return restored

    def _note_picks(self, intent: dict[str, Any], cards: list[dict[str, Any]], selected: set[str]) -> None:
        """F8 shortlist (every fresh pick of the request) and F11 pick history. No score change."""
        fresh = [c for c in cards if c["candidate_id"] in selected and c["slot"] != "kept"]
        if not fresh:
            return
        views = {(v["product_id"], v["target_id"]): v for v in self._products(intent)}
        shortlist = intent.setdefault("shortlist", [])
        known = {(s["product_id"], s["target_id"]) for s in shortlist}
        history = intent.setdefault("pick_history", [])
        for card in fresh:
            key = (card["product_id"], card["target_id"])
            view = views.get(key)
            history.append({"turn": intent["turn"], "target_id": card["target_id"], "facts": card["facts"]})
            if key in known or view is None:
                continue
            known.add(key)
            shortlist.append({"product_id": card["product_id"], "target_id": card["target_id"], "turn": intent["turn"],
                              "image_id": view["image_id"], "image_version": view["image_version"]})
        intent["shortlist"] = shortlist[-grid_plan.MAX_SHORTLIST:]
        intent["pick_history"] = history[-grid_plan.MAX_PICK_HISTORY:]

    def _clarify(self, intent: dict[str, Any], cards: list[dict[str, Any]], selected: set[str],
                 axes: list[str]) -> dict[str, Any] | None:
        """F4: one model-written question with 2-3 options over the differing axes. None -> chip fallback."""
        labels = {k: v["label_ko"] for k, v in self.bridge.registry.describe()["product_information"].items()}
        payload = clarify_payload(cards, selected, axes, labels)
        try:
            raw = self._call(intent, "clarify", CLARIFY_INSTRUCTIONS, payload, clarify_schema(tuple(axes)))
            return validate_clarify(raw, axes, labels)
        except Exception:
            return None

    @staticmethod
    def _differing_axes(cards: list[dict[str, Any]], selected: set[str]) -> list[str]:
        chosen = [c for c in cards if c["candidate_id"] in selected]
        rest = [c for c in cards if c["candidate_id"] not in selected]
        axes = []
        for axis in sorted({a for c in cards for a in c["facts"]} - set(NON_HYPOTHESIS_AXES)):
            a = {v for c in chosen for v in c["facts"].get(axis) or []}
            b = {v for c in rest for v in c["facts"].get(axis) or []}
            if a and a != b:
                axes.append(axis)
        return axes

    def _answer(self, intent: dict[str, Any], event: dict[str, Any], scope: str) -> None:
        """Question loop (graph/questions.py): apply an answer, or rebuild the question in the mode the user chose."""
        question, answer = intent.get("ask"), event["answer"]
        intent["answer_changed"] = False
        if not questions.valid_answer(question, answer):
            return
        self._chat_answer(intent, question, answer)
        if structured.on(intent):  # ADR 0030: the answer is a state transition, not a gain
            intent["answer_changed"] = structured.answer(intent, question, answer, self._products(intent), self._labels())
            if not intent["answer_changed"] and not intent.get("ask") and intent.get("last_grid"):
                # skip / unsure: the cards that waited under the question are the screen now (a screen without a question)
                intent["outcome"] = "grid"
                structured.note_screen(intent, len(intent["last_grid"]["cards"]))
            return
        if answer["choice"] == "switch":
            target = question["target_id"]
            pool = grid_plan.eligible(self._products(intent), target, intent, scope)[0]
            candidate = {"id": f"{target}:{question['axis']}", "target_id": target, "axis": question["axis"], "kind": "switch",
                         "values": [o["value"] for o in question["options"] if "value" in o]}
            questions.RANKER.set(self._ranker(intent))
            modes, built = questions.allowed(candidate, pool, self._labels())
            if answer["switch_to"] in built:
                questions.log(intent, {"turn": intent["turn"], "event": "switch", "question_id": question["question_id"],
                                       "decision": {"candidate_id": candidate["id"], "mode": answer["switch_to"],
                                                    "decided_by": "user", "reason": "user_switch", "allowed": modes}})
                # 3-mapping 10절: the switched mode holds for this axis for the rest of the request.
                intent.setdefault("mode_pref", {})[candidate["id"]] = answer["switch_to"]
                rebuilt = dict(built[answer["switch_to"]])
                intent["ask"] = {k: v for k, v in question.items() if k not in ("layout", "base", "term", "products")} | {
                    "layout": rebuilt.pop("layout", None), **rebuilt, "mode": answer["switch_to"],
                    "switch_to": [m for m in modes if m != answer["switch_to"] and m in questions.SWITCH_MODES]}
            return
        views = {(v["product_id"], v["target_id"]): v for v in self._products(intent)}
        base = question.get("base")
        base_view = views.get((base["product_id"], question["target_id"])) if base else None
        intent["answer_changed"] = bool(questions.interpret(intent, question, answer, scope, base_view, self._scales()))
        if question["mode"] == "select_images" and answer["choice"] == "options":
            picked = [o for o in question["options"] if o["id"] in answer["option_ids"]]
            self._note_question_picks(intent, [views[(o["product_id"], question["target_id"])] for o in picked
                                               if (o["product_id"], question["target_id"]) in views])
        intent["ask"] = None

    def _note_question_picks(self, intent: dict[str, Any], views: list[dict[str, Any]]) -> None:
        """Products picked inside an image question join the shortlist like grid picks (F8). No extra score."""
        shortlist = intent.setdefault("shortlist", [])
        known = {(s["product_id"], s["target_id"]) for s in shortlist}
        history = intent.setdefault("pick_history", [])
        for view in views:
            history.append({"turn": intent["turn"], "target_id": view["target_id"], "facts": view["facts"]})
            if (view["product_id"], view["target_id"]) not in known:
                shortlist.append({"product_id": view["product_id"], "target_id": view["target_id"], "turn": intent["turn"],
                                  "image_id": view["image_id"], "image_version": view["image_version"]})
        intent["shortlist"] = shortlist[-grid_plan.MAX_SHORTLIST:]
        intent["pick_history"] = history[-grid_plan.MAX_PICK_HISTORY:]

    @staticmethod
    def _note_hints(intent: dict[str, Any], event: dict[str, Any]) -> None:
        """Code-checked user-state facts the mode choice may cite (3-mapping 8절). Text itself stays in the store."""
        hints = event.get("hints") or {}
        if "text_len" in hints:
            intent["last_text_len"] = hints["text_len"]
        if hints.get("mode_hint"):
            intent["mode_hint"] = hints["mode_hint"]
        if hints.get("show"):
            intent["show_hint"] = True

    def _text_answer(self, intent: dict[str, Any], event: dict[str, Any]) -> None:
        """A free-text reply closes the open question; parse_turn reads the text like any other (2-feedback 4절)."""
        question = intent["ask"]
        unknown = bool((event.get("hints") or {}).get("unknown_term"))
        questions.log(intent, {"turn": intent["turn"], "event": "text_answer", "question_id": question["question_id"],
                               "mode": question["mode"], "unknown_term": unknown})
        self._chat_mark(intent, question["question_id"], {"choice": "text"})
        if unknown and question.get("axis") and structured.on(intent) and question.get("study"):
            intent["study_requeue"] = deepcopy(question)
        if unknown and question.get("axis") and question["kind"] == "gap":
            terms = intent.setdefault("term_unknown", [])
            if question["axis"] not in terms:
                terms.append(question["axis"])
            intent["requeue"] = {"target_id": question["target_id"], "axis": question["axis"], "prefer": "photo_chips"}
        intent["ask"] = None

    def _scales(self) -> dict[str, Any]:
        """Ordinal score tables from the runtime dictionary (value_shape.scale; Length per garment group)."""
        pi = self.bridge.registry.describe()["product_information"]
        return {axis: entry["value_shape"]["scale"] for axis, entry in pi.items()
                if isinstance(entry.get("value_shape"), dict) and isinstance(entry["value_shape"].get("scale"), dict)}

    def _labels(self) -> dict[str, str]:
        labels = {k: v["label_ko"] for k, v in self.bridge.registry.describe()["product_information"].items()}
        if grid_plan.ui_mode() == "chat":  # question prompts say "핏은", not "핏(여유)는"
            labels = {k: re.sub(r"\s*\(.*?\)", "", v) for k, v in labels.items()}
        return labels

    # Chat panel edits wait for "이 조건으로 다시 찾기" (an explore) instead of redrawing the cards on every tap.
    PANEL_ACTIONS = ("pin", "unpin", "remove", "said_remove", "said_hard", "said_soft", "visual_remove", "memory_off", "memory_on",
                     "confirm", "hyp_drop", "vibe_reset", "vibe_text_off") + understanding.ACTIONS

    def _adjust(self, intent: dict[str, Any], event: dict[str, Any], scope: str) -> None:
        action, key = event["action"], event.get("key")
        if action in understanding.ACTIONS:
            if it.panel(intent) and structured.on(intent):
                understanding.command(intent, event, self.bridge.registry)
            return
        if action in self.PANEL_ACTIONS and not it.panel(intent):
            return  # ADR 0025 B/L1: there is no understanding panel to edit
        if action in self.PANEL_ACTIONS and grid_plan.ui_mode() == "chat":
            intent["panel_dirty"] = True
        if action == "pin" and key:
            if not any(p["key"] == key for p in intent["pinned"]):
                intent["pinned"].append({"key": key})
            intent["excluded"] = [k for k in intent["excluded"] if k != key]
        elif action == "unpin" and key:
            intent["pinned"] = [p for p in intent["pinned"] if p["key"] != key]
        elif action == "remove" and key:
            intent["pinned"] = [p for p in intent["pinned"] if p["key"] != key]
            if key not in intent["excluded"]:
                intent["excluded"].append(key)
        elif action == "unhide":
            intent["hidden"] = []
            intent["dislikes"] = {}
        elif action == "reason" and intent["reason_prompt"]:
            prompt = intent["reason_prompt"]
            feature = event.get("feature")
            if feature in prompt["axes"]:
                cards = prompt.get("cards") or (intent["last_grid"] or {}).get("cards", [])
                scoring.apply_reason_axis(intent, cards, set(prompt["selected"]), feature, scope)
            intent["reason_prompt"] = None
            intent["clarify"] = None
        elif action == "reason_skip":
            intent["reason_prompt"] = None
            intent["clarify"] = None
        elif action == "vibe_reset":  # proposed ADR 0027 [느낌 지우기]: said feelings and passed photos go, picks stay
            vibe.reset(intent)
        elif action == "vibe_text_off" and key:  # drop one said feeling; the photos keep their part
            vibe.drop_text(intent, key)
        elif action == "shortlist_remove" and key:  # F8: leaves value scores untouched
            intent["shortlist"] = [s for s in intent.get("shortlist", []) if s["product_id"] != key]
            intent["kept"] = [k for k in intent["kept"] if k["product_id"] != key]
        elif action in ("memory_off", "memory_on") and key:
            off = [m for m in intent["memory_off"] if m != key]
            intent["memory_off"] = off + [key] if action == "memory_off" else off
        elif action in ("differ", "novelty_yes"):
            intent["memory_mode"] = "dim"
            intent["novelty_prompt"] = "done"
        elif action == "novelty_no":
            intent["novelty_prompt"] = "done"
        elif action == "memory_full":
            intent["memory_mode"] = "normal"
        elif action in ("taste_yes", "taste_no") and intent["taste_prompt"]:
            if action == "taste_yes" and intent["taste_prompt"]["memory_id"] not in intent["memory_off"]:
                intent["memory_off"].append(intent["taste_prompt"]["memory_id"])
            intent["taste_prompt"] = None
        elif action in ("link_off", "link_on"):
            for link in intent["links"]:
                link["enabled"] = action == "link_on"
        elif action == "visual_remove" and key:  # ADR 0022: the user's x on a visual-condition chip
            intent["visual_conditions"] = [v for v in intent.get("visual_conditions", []) if v["id"] != key]
        elif action == "set_base" and key:  # "있으면 좋아요": the user picks which chosen product is the base
            self._set_base(intent, key, scope)
        elif action == "confirm" and key:  # dashed hypothesis chip tapped: confirmed reading, L3 (2-feedback 5절)
            if any(scoring.score_key(h["target_id"], scope, h["axis"], v) == key for h in intent["hypotheses"] for v in h["values"]):
                questions._confirm(intent, key)
        elif action == "hyp_drop" and key:  # x on a dashed chip: drop it from the hypothesis only (value L0)
            for h in intent["hypotheses"]:
                h["values"] = [v for v in h["values"] if scoring.score_key(h["target_id"], scope, h["axis"], v) != key]
            intent["hypotheses"] = [h for h in intent["hypotheses"] if h["values"]]
        elif action in ("said_hard", "said_soft") and key:  # chat panel: move a named value between 꼭 and 좋아하는 것
            for wish in intent["wishes"]:
                if wish["key"] == key:
                    wish["forced"], wish["relaxed"] = action == "said_hard", action == "said_soft"
            it.derive(intent)
            intent["fea_signature"] = it.fea_signature(intent)
        elif action == "said_remove" and key:  # x on a value the user named: release it (the memory candidate stays)
            intent["wishes"] = [w for w in intent["wishes"] if w["key"] != key]
            it.derive(intent)
            intent["fea_signature"] = it.fea_signature(intent)  # releasing a value is not a reason to re-read impressions

    def _start(self, intent: dict[str, Any], start: dict[str, Any]) -> None:
        """ADR 0015: gender, situation chip, consented memories and free-situation linking."""
        intent["started"] = True
        intent["gender"] = start.get("gender")
        if start.get('continuation'):
            context = start['continuation']
            intent['preferences'] = deepcopy(context['preferences'])
            intent['situations'] = deepcopy(context['situations'])
            intent['continued_from'] = context['request_id']
        situation = start.get("situation")
        if situation:
            intent["situations"] = [situation]
        if start.get("condition") in it.CONDITIONS:
            intent["condition"] = start["condition"]
            intent["lt_memories"] = []  # ADR 0025: study conditions never read consented memories
            self._check_ready(intent)
            return
        if grid_plan.ui_mode() == "chat":
            # ADR 0024: every chat conversation stands alone. No long-term memory is read (no priors, memory chips,
            # novelty slots or situation links); nothing is saved at the end.
            intent["lt_memories"] = []
            return
        try:
            intent["lt_memories"] = self.bridge.long_term_memories(intent["request_id"])
        except StyleMateError as failure:
            intent["warnings"] = (intent["warnings"] + [f"memory_unavailable:{failure.code}"])[-50:]
            intent["lt_memories"] = []
        past = mem.past_free_situations(intent["lt_memories"])
        if situation and mem.is_free(situation) and past:
            if situation["raw"] in past:
                intent["links"] = [{"raw": situation["raw"], "past": situation["raw"], "enabled": True}]
                return
            try:
                raw = self._call(intent, "situation_link", mem.LINK_INSTRUCTIONS,
                                 {"current_situation": situation["raw"], "past_situations": past}, mem.link_schema())
                match = mem.validate_link(raw, past)
            except Exception:
                intent["warnings"] = (intent["warnings"] + ["situation_link_unavailable"])[-50:]
                match = None
            if match:
                intent["links"] = [{"raw": situation["raw"], "past": match, "enabled": True}]

    def _interpret(self, intent: dict[str, Any], event: dict[str, Any]) -> None:
        bridge = self.bridge
        request_id = intent["request_id"]

        def record(result: Any, error: StyleMateError | None) -> bool:
            try:
                bridge.record_extraction(request_id, event["command_id"], event["feedback_ref"], result, error)
                return True
            except StyleMateError as failure:  # closed/deleted/superseded: never apply late results
                intent["pending_error"] = intent["pending_error"] or failure.code
                intent["outcome"] = "stale"
                return False

        try:
            sources, aliases = bridge.sources(request_id, event["feedback_ref"])
        except StyleMateError as failure:
            intent["pending_error"], intent["outcome"] = failure.code, "stale"
            return
        try:
            if not sources:
                record({"candidates": [], "questions": []}, None)
                return
            payload, registry = build_payload(sources, intent["targets"], bridge.registry, intent["situations"])
            raw = self._call(intent, "parse", PARSE_INSTRUCTIONS, payload, parse_schema_v2())
            parsed = validate_parse_v2(raw, payload, registry, intent["situations"])
            result, warnings = to_v1_extraction(parsed, payload, registry, intent["situations"])
        except StyleMateError as error:
            intent["pending_error"] = error.code
            record(None, error)
            return
        except Exception:  # transport bugs must not escape the interrupt loop
            intent["pending_error"] = "provider_error"
            record(None, StyleMateError("provider_error"))
            return
        for candidate in result["candidates"]:
            candidate["source_ids"] = [aliases[s] for s in candidate["source_ids"]]
        result["questions"] = []  # the graph keeps one question queue (decision 6)
        if not record(result, None):
            return
        turn_tag = f"t{len(intent['processed']) + 1}"
        parsed["aliases"] = aliases
        it.merge_parse(intent, parsed, turn_tag)
        intent["warnings"] = (intent["warnings"] + warnings)[-50:]
        if structured.on(intent):
            structured.absorb_wishes(intent, [w for w in intent["wishes"] if w["key"].startswith(f"{turn_tag}-")])

    AGENT_ATTEMPTS = 2  # one retry when the whole answer fails JSON/schema checks (ADR 0022)

    def _screen(self, intent: dict[str, Any], open_question: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Products the user can point at with "이것보다": the last grid, the open question's photos and base."""
        seen, screen = set(), []
        items = [(c["product_id"], c["target_id"], c.get("facts") or {}) for c in (intent["last_grid"] or {}).get("cards", [])]
        if open_question:
            tid = open_question["target_id"]
            items += [(o["product_id"], tid, {}) for o in open_question.get("options", []) if o.get("product_id")]
            if open_question.get("base"):
                items.append((open_question["base"]["product_id"], tid, open_question["base"].get("facts") or {}))
        views = {(v["product_id"], v["target_id"]): v for v in self._products(intent)} if items else {}
        for product_id, target_id, facts in items:
            if (product_id, target_id) in seen:
                continue
            seen.add((product_id, target_id))
            facts = facts or (views.get((product_id, target_id)) or {}).get("facts") or {}
            screen.append({"product_id": product_id, "target_id": target_id, "title": (views.get((product_id,target_id)) or {}).get("title"),
                           "facts": {a: list(facts[a]) for a in ("Type", "Fit", "Tone", "Length", "Weight", "Color", "Style", "Detail", "Texture", "Pattern") if a in facts}})
        return screen

    def _interpret_agent(self, intent: dict[str, Any], event: dict[str, Any], open_question: dict[str, Any] | None) -> None:
        """⑤ agent · ⑥ check (ADR 0022): one call for a turn with text, tools checked one by one."""
        bridge = self.bridge
        request_id = intent["request_id"]
        intent["agent_turn"] = True

        def record(result: Any, error: StyleMateError | None) -> bool:
            try:
                bridge.record_extraction(request_id, event["command_id"], event["feedback_ref"], result, error)
                return True
            except StyleMateError as failure:
                intent["pending_error"] = intent["pending_error"] or failure.code
                intent["outcome"] = "stale"
                return False

        try:
            sources, aliases = bridge.sources(request_id, event["feedback_ref"])
        except StyleMateError as failure:
            intent["pending_error"], intent["outcome"] = failure.code, "stale"
            return
        if not sources:
            record({"candidates": [], "questions": []}, None)
            return
        # Question candidates as they stand BEFORE this text is applied (5-3: recomputed after).
        study = structured.on(intent)
        if study:  # ADR 0030: question candidates come from the evidence state, not from score uncertainty
            scope = it.scope_of(intent)
            found = structured.candidates(intent, self._products(intent))
            option_view, facts = structured.option_view(found), questions.facts(intent, [])
        else:
            pools, fixed, products, scope = self._question_inputs(intent)
            options = questions.options_for(intent, pools, fixed, self._labels(), products, scope, self._scales())
            option_view, facts = questions.option_view(options), questions.facts(intent, [o["candidate"] for o in options])
        open_view = None
        if open_question:
            open_view = {"target_id": open_question["target_id"], "axis": open_question.get("axis"), "mode": open_question["mode"],
                         "prompt": open_question.get("prompt"),
                         "options": [o.get("label") for o in open_question.get("options", [])]}
        error: StyleMateError | None = None
        out = parsed = result = None
        warnings: list[str] = []
        names = ag.STUDY_TOOL_NAMES if study else ag.TOOL_NAMES  # condition B has its own shopping-agent path (ADR 0030)
        instructions = ag.STUDY_INSTRUCTIONS if study else ag.AGENT_INSTRUCTIONS
        evidence = []
        for attempt in range(self.AGENT_ATTEMPTS):
            try:
                payload, registry = ag.build_agent_payload(
                    sources, intent["targets"], bridge.registry, intent["situations"], open_view,
                    option_view, facts, self._screen(intent, open_question))
                if study:
                    evidence = payload["current_evidence"] = ag.evidence_spans(payload)
                    payload["readings"] = structured.readings(intent)
                    payload["dialogue"] = dialogue.payload(intent, self._products(intent))
                if free_talk.enabled():
                    # the fixed instructions stay as they are; the rule travels with the dates
                    payload["when"] = dict(when.view(" ".join(x["content"] for x in payload["sources"] if x["kind"] == "user_text")),
                                           rule=WHEN_RULE)
                raw = self._call(intent, "agent" if attempt == 0 else "agent_retry", instructions, payload,
                                 ag.agent_schema(names, questions.STUDY_MODES if study else questions.MODE_NAMES))
                out = ag.convert(raw, payload, registry, names)
                # named_value (converted to PI), second_question and not_in_condition are deliberate drops: a repair
                # call (~10 s) cannot improve them
                serious = [r for r in out["rejected"] if not str(r.get("reason", "")).startswith(
                    ("named_value", "second_question", "not_in_condition"))]
                if study and attempt == 0 and serious:
                    # Partial tool failures used to masquerade as a successful turn. Recover once, preserving
                    # already validated tools; evidence/dictionary checks still run on every repaired proposal.
                    repair_payload = dict(payload, repair={"rejected": out["rejected"],
                        "previous_response": raw,
                        "instruction": "Repair rejected tools using current_evidence IDs. Return missing/repaired tools only. "
                                       "Preserve every independent clause including visual/physical requests."})
                    try:
                        repaired = self._call(intent, "agent_repair", instructions, repair_payload,
                                             ag.agent_schema(names, questions.STUDY_MODES))
                        repair_out = ag.convert(repaired, payload, registry, names)
                        calls = out["kept_calls"] + repair_out["kept_calls"]
                        unique = list({json.dumps(c, sort_keys=True, ensure_ascii=False): c for c in calls}.values())
                        combined = {"situations": raw.get("situations", []), "tools": unique}
                        out = ag.convert(combined, payload, registry, names)
                        out["rejected"] += repair_out["rejected"]
                        questions.log(intent, {"turn": intent["turn"], "event": "agent_recovery",
                                              "remaining_rejected": repair_out["rejected"]})
                    except StyleMateError as failure:
                        questions.log(intent, {"turn": intent["turn"], "event": "agent_recovery", "error": failure.code})
                parsed = validate_parse_v2(out["parse"], payload, registry, intent["situations"])
                result, warnings = to_v1_extraction(parsed, payload, registry, intent["situations"])
                error = None
                break
            except StyleMateError as failure:
                error = failure
                if failure.code.startswith("provider_") or failure.code in ("invalid_input", "stale_context"):
                    break  # transport or input faults are not retried; only a malformed answer is
            except Exception:
                error = StyleMateError("provider_error")
                break
        if error is not None or out is None:
            intent["pending_error"] = (error or StyleMateError("provider_error")).code
            record(None, error or StyleMateError("provider_error"))
            if study:
                dialogue.record_requirements(intent, {"kept_calls": [], "requirements": []}, evidence)
            questions.log(intent, {"turn": intent["turn"], "event": "agent", "ok": False, "error": intent["pending_error"]})
            return  # the rule decides this turn's question (no ask_question preset)
        for candidate in result["candidates"]:
            candidate["source_ids"] = [aliases[s] for s in candidate["source_ids"]]
        result["questions"] = []
        if not record(result, None):
            return
        rejected = list(out["rejected"])
        turn_tag = f"t{len(intent['processed']) + 1}"
        known_quotes = {n.get("quote") for n in intent["fea_needs"]}
        impression_keys = {imp["wish_key"] for imp in out["impressions"]}
        kept_wishes = []
        for wish in parsed["wishes"]:
            if wish["key"] in impression_keys and wish["quote"] in known_quotes:
                rejected.append({"tool": "add_impression", "reason": "duplicate_impression"})
                continue
            kept_wishes.append(wish)
        parsed["wishes"] = kept_wishes
        self._replace_named(intent, parsed["wishes"], impression_keys)
        parsed["aliases"] = aliases
        it.merge_parse(intent, parsed, turn_tag)
        if free_talk.enabled():  # final app: "다음주" counted from today becomes the season to dress for
            when.add_season(intent, sources, turn_tag)
        intent["warnings"] = (intent["warnings"] + warnings)[-50:]
        kept = {w["key"] for w in kept_wishes}
        if study:
            physical_quotes = [r['quote'] for r in out.get('requirements', []) if r['verification'] == 'physical']
            out['visual'] = [c for c in out['visual'] if not any(q in c['quote'] or c['quote'] in q for q in physical_quotes)]
            for impression in out['impressions']:
                if any(q in impression['quote'] or impression['quote'] in q for q in physical_quotes):
                    impression['en'] = None
        if study:  # the user's words first, so no reading fills an axis they just named
            structured.absorb_wishes(intent, [w for w in intent["wishes"] if w["key"].startswith(f"{turn_tag}-")],
                                     {f"{turn_tag}-{key}" for key in out["replaces"]},
                                     {f"{turn_tag}-{imp['wish_key']}": imp["en"] for imp in out["impressions"] if imp.get("en")})
            rejected += structured.reject_readings(intent, out["rejections"])
            structured.apply_focus(intent, out.get("focus", []))
            if out.get("focus_dropped"):
                questions.log(intent, {"turn": intent["turn"], "event": "type_by_focus_item", "quotes": out["focus_dropped"]})
        self._agent_hypotheses(intent, [imp for imp in out["impressions"] if imp["wish_key"] in kept], turn_tag, rejected)
        if study:
            structured.absorb_hypotheses(intent, intent["hypotheses"])
            structured.absorb_visual(intent, out["visual"])
        if vibe.enabled(intent) and self.vision is not None:  # proposed ADR 0027: the feeling also starts the photo search
            for imp in out["impressions"]:
                if imp["wish_key"] in kept and imp.get("en"):
                    vibe.note_text(intent, imp["target_id"], imp["en"], imp["quote"])
        fixed = it.fixed_axes(intent)  # a value the user named now settles that axis: earlier readings of it go
        intent["hypotheses"] = [h for h in intent["hypotheses"] if h["axis"] not in fixed.get(h["target_id"], [])]
        self._agent_visual(intent, out["visual"])
        applied_axes = set()
        successful_axes = set()
        for critique in out["critiques"]:  # independent axes in one sentence must all survive
            if critique["axis"] in applied_axes:
                rejected.append({"tool": "critique", "reason": "duplicate_axis"})
                continue
            applied_axes.add(critique["axis"])
            reason = self._agent_critique(intent, critique, scope)
            if reason:
                rejected.append({"tool": "critique", "reason": reason})
            else:
                successful_axes.add(critique["axis"])
        if out["ask"] is not None:
            intent["agent_ask"] = out["ask"]
        dialogue.finish(intent)
        if study:
            edited = {c["axis"] for c in intent.get("turn_changes", []) if c.get("axis")}
            applied = successful_axes
            for missing in dialogue.ordinal_fallback(intent, event.get("chat_text") or ""):
                literal_fit = missing["axis"] == "Fit" and any(w in (event.get("chat_text") or "") for w in ("레귤러", "슬림핏", "슬림 핏", "오버핏", "여유 핏"))
                if missing["axis"] not in applied and ((intent.get("refinement") or {}).get("automatic") or missing["axis"] not in edited or not literal_fit):
                    issue = self._agent_critique(intent, missing, scope)
                    questions.log(intent, {"turn": intent["turn"], "event": "reference_repair", "axis": missing["axis"], "result": issue or "applied"})
            dialogue.finish(intent)
            dialogue.record_requirements(intent, out, payload.get("current_evidence", []))
            # PI coverage belongs to each semantic requirement, never to its whole source sentence.
            # Partial mappings retain their visual residual even if a PI or feeling tool also ran.
            existing = {(c['target_id'], c['target'], c.get('en')) for c in out['visual']}
            state = preferences.ensure(intent)
            existing.update((p['target_id'], p['text'], p.get('en'))
                            for bucket in structured.SETTLED for p in preferences.active(state, bucket, kind='visual'))
            for req in dialogue.active_requirements(intent):
                if (req['verification'] == 'appearance' and req.get('en')
                        and req.get('pi_coverage') != 'exact'):
                    condition = {'target_id': req['target_id'], 'target': req['summary'][:40],
                                 'direction': 'absent' if req['polarity'] == 'avoid' else 'present',
                                 'strength': 'want', 'quote': req['quote'], 'en': req['en']}
                    key = (condition['target_id'], condition['target'], condition['en'])
                    if key not in existing:
                        structured.absorb_visual(intent, [condition])
                        self._agent_visual(intent, [condition])
                        existing.add(key)
        quotes = [imp["quote"] for imp in out["impressions"] if imp["wish_key"] in kept]
        if quotes:
            intent["impression_note"] = quotes
        questions.log(intent, {"turn": intent["turn"], "event": "agent", "ok": True, "accepted": out["accepted"],
                               "rejected": rejected, "ask": out["ask"], "parse_warnings": parsed["warnings"]})

    @staticmethod
    def _replace_named(intent: dict[str, Any], wishes: list[dict[str, Any]], impression_keys: set[str]) -> None:
        """update_pi on an axis the user already named replaces the earlier preferred value (agent-pipeline 결정)."""
        for wish in wishes:
            if wish["key"] in impression_keys or wish["polarity"] != "prefer":
                continue
            for binding in wish["pi"]:
                for old in intent["wishes"]:
                    other_target = wish["target_id"] is not None and old["target_id"] not in (wish["target_id"], None)
                    if old["polarity"] != "prefer" or other_target:
                        continue
                    if any(b["feature"] == binding["feature"] for b in old["pi"]):
                        old["pi"] = [b for b in old["pi"] if b["feature"] != binding["feature"]]
                        questions.log(intent, {"turn": intent["turn"], "event": "replaced", "axis": binding["feature"],
                                               "wish": old["key"]})
        intent["wishes"] = [w for w in intent["wishes"] if w["pi"] or w["fea"] or w["price"] is not None]

    def _agent_hypotheses(self, intent: dict[str, Any], impressions: list[dict[str, Any]], turn_tag: str,
                          rejected: list[dict[str, str]]) -> None:
        """add_impression hypotheses go through validate_hypotheses; no second hypothesis call this turn."""
        it.derive(intent)
        if impressions:
            raw = {"hypotheses": []}
            for imp in impressions:
                targets = [imp["target_id"]] if imp["target_id"] else [t["target_id"] for t in intent["targets"]]
                for h in imp["hypotheses"]:
                    for target_id in targets:
                        raw["hypotheses"].append({"id": f"a{len(raw['hypotheses']) + 1}", "target_id": target_id,
                                                  "fea_keys": [f"{turn_tag}-{imp['wish_key']}"], "axis": h.get("axis"),
                                                  "values": h.get("values"), "reason": f"'{imp['quote']}'에서 읽은 해석"})
            scope = it.scope_of(intent)
            excluded: dict[tuple[str, str], list[str]] = {}
            for key in intent["excluded"]:
                target_id, key_scope, axis, value = scoring.split_key(key)
                if key_scope == scope:
                    excluded.setdefault((target_id, axis), []).append(value)
            payload = build_hypothesis_payload(intent["fea_needs"], intent["situations"], intent["targets"], self.bridge.registry,
                                               it.fixed_axes(intent),
                                               [{"target_id": t, "axis": a, "values": v} for (t, a), v in excluded.items()])
            try:
                new, warnings = validate_hypotheses(raw, payload, self.bridge.registry)
            except StyleMateError:
                new, warnings = [], ["hypothesis_dropped"]
            rejected += [{"tool": "add_impression", "reason": w} for w in warnings]
            needs = {n["key"] for n in intent["fea_needs"]}
            keep = [h for h in intent["hypotheses"] if all(k in needs for k in h["fea_keys"])]
            merged = keep + new
            intent["hypotheses"] = [dict(h, id=f"h{i + 1}") for i, h in enumerate(merged)]
            intent["hyp_turn"] = intent["turn"]
        # The agent already read the impressions: _propose_hypotheses must not call the model again.
        intent["fea_signature"] = it.fea_signature(intent)

    @staticmethod
    def _agent_visual(intent: dict[str, Any], conditions: list[dict[str, Any]]) -> None:
        """Stored and shown as a chip (status unchecked); with SigLIP2 vectors the next ranking checks it (Phase 4)."""
        stored = intent.setdefault("visual_conditions", [])
        for condition in conditions:
            same = next((c for c in stored if c["target"] == condition["target"] and c["target_id"] == condition["target_id"]), None)
            entry = dict(condition, status="unchecked", turn=intent["turn"])
            if same:
                stored[stored.index(same)] = dict(entry, id=same["id"])
            else:
                stored.append(dict(entry, id=f"v{len(stored) + 1}"))
            intent.setdefault("notices", []).append({"kind": "visual", "text": ag.visual_sentence(condition)})
            questions.log(intent, {"turn": intent["turn"], "event": "visual_condition", "target": condition["target"],
                                   "direction": condition["direction"], "strength": condition["strength"], "status": "unchecked"})

    def _agent_critique(self, intent: dict[str, Any], critique: dict[str, Any], scope: str) -> str | None:
        """"이것보다 ~": the same move as relative_adjust. Returns a rejection reason, or None when applied."""
        references = (intent.get("refinement") or {}).get("product_ids", [])
        if references:
            # Bind deictic words to the explicit selection, even when a model picked another visible ID.
            critique = dict(critique, base_product_id=references[0])
        view = next((v for v in self._products(intent) if v["product_id"] == critique["base_product_id"]), None)
        if view is None:
            return "base_not_found"
        if references and structured.on(intent):
            context = intent.get('refinement') or {}
            views = [p for p in self._products(intent) if p['product_id'] in references and p['target_id']==view['target_id']]
            if any(questions.v3_score(p, critique['axis']) is None for p in views) or not views:
                intent['dialogue_issue'] = f"비교 기준 상품의 {ag.AXIS_WORDS[critique['axis']]} 정보가 충분하지 않아 상대 비교를 확인하지 못했어요."
                return 'reference_attribute_unknown'
            literal = next((m for m in dialogue.relative_moves((intent.get('chat_in') or {}).get('text') or '')
                            if m['axis']==critique['axis']),None)
            if literal:
                critique = dict(critique,direction=literal['direction'],step=literal['step'],quote=literal['quote'])
            if context.get('automatic'):
                if critique['axis']=='Length' and questions.v3_group(view,'Length')=='top':
                    intent['dialogue_issue'] = '상의의 소매와 몸판 기장은 구분해 확인해야 해요. 어느 부분을 바꾸고 싶은지 알려 주세요.'
                    return 'ambiguous_length'
                values = [questions.v3_score(p,critique['axis']) for p in views]
                if context.get('all_members'):
                    base = (max if critique['direction']>0 else min)(values)
                else:
                    base = median(values)
                view = deepcopy(view)
                view.setdefault('v3',{}).setdefault('axes',{}).setdefault(critique['axis'],{})['score'] = base
                comparison = {'base':base,'direction':critique['direction'],'source':'latest_grid',
                              'product_ids':[p['product_id'] for p in views],
                              'aggregation':'all' if context.get('all_members') else 'median'}
                critique = dict(critique,group_comparison=comparison)
                intent.setdefault('relative_comparisons',[]).append(dict(comparison,axis=critique['axis']))
            else:
                view = (max if critique['direction']>0 else min)(views,key=lambda p:questions.v3_score(p,critique['axis']))
        if references:
            questions.log(intent, {"turn": intent["turn"], "event": "reference_binding", "references": references,
                                   "base_product_id": view["product_id"], "axis": critique["axis"]})
        base = questions.v3_score(view, critique["axis"])
        if base is None:
            return "no_base_score"
        if structured.on(intent):  # ADR 0030: the move replaces that axis' reading; no gain, no score target
            reason = structured.critique(intent, view, critique, self._scales())
            if reason:
                intent["dialogue_issue"] = "기준 상품보다 그 방향으로 바꿀 수 있는 속성 값이 없어요. 원하시는 구체적인 느낌을 알려 주세요."
                return reason
            kind = (view["facts"].get("Type") or [None])[0]
            intent["critique_note"] = {"target_id": view["target_id"], "axis": critique["axis"], "direction": critique["direction"],
                                       "base": base, "base_product_id": view["product_id"],
                                       "kind": value_label("Type", kind) if kind else None}
            return None
        changed = questions.apply_relative(intent, view["target_id"], scope, view, critique["axis"], critique["direction"],
                                           critique["step"], self._scales(), said=critique.get("quote"))
        if not changed:
            return "no_move"
        kind = (view["facts"].get("Type") or [None])[0]
        intent["critique_note"] = {"target_id": view["target_id"], "axis": critique["axis"], "direction": critique["direction"],
                                   "base": base, "base_product_id": view["product_id"],
                                   "kind": value_label("Type", kind) if kind else None}
        return None

    def _update_intent(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        if intent.get('browse_more'):
            study.note_input(intent, state['event'] or {})
            return {'intent': intent}
        if intent.get('interaction_only'):return {'intent':intent}
        if intent.get("event", {}).get("type") == "save":
            return {"intent": intent}
        if it.condition(intent) == "B":
            baseline.clear_attributes(intent)
            study.note_input(intent, state["event"] or {})
            return {"intent": intent}
        it.derive(intent)
        study.note_input(intent, state["event"] or {})  # ADR 0025 study log (study conditions only)
        mem.refresh_priors(intent, it.fixed_axes(intent))
        return {"intent": intent}

    def _propose_hypotheses(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        if intent.get('browse_more'):
            return {'intent': intent}
        if intent.get('interaction_only'):return {'intent':intent}
        if intent.get("event", {}).get("type") == "save":
            return {"intent": intent}
        if intent.get('event', {}).get('type') == 'adjust' and intent['event'].get('action') in understanding.ACTIONS:
            return {'intent': intent}
        signature = it.fea_signature(intent)
        if intent["pending_error"]:
            return {"intent": intent}
        if not it.infers(intent):  # ADR 0025 B: no FEA->PI hypotheses
            intent["hypotheses"] = []
            return {"intent": intent}
        selection = None
        if signature == intent["fea_signature"]:
            # F1: also refresh when picks share a value on an axis no hypothesis explores.
            # ADR 0030 L1/L2: shared values of the picks become hypotheses in code (structured.note_feedback).
            selection = None if structured.on(intent) else refresh_selection(intent)
            if selection is None:
                return {"intent": intent}
        intent["fea_signature"] = signature
        if not intent["fea_needs"]:
            intent["hypotheses"] = []
            return {"intent": intent}
        scope = it.scope_of(intent)
        excluded: dict[tuple[str, str], list[str]] = {}
        for key in intent["excluded"]:
            target_id, key_scope, axis, value = scoring.split_key(key)
            if key_scope == scope:
                excluded.setdefault((target_id, axis), []).append(value)
        payload = build_hypothesis_payload(intent["fea_needs"], intent["situations"], intent["targets"], self.bridge.registry,
                                           it.fixed_axes(intent),
                                           [{"target_id": t, "axis": a, "values": v} for (t, a), v in excluded.items()],
                                           selection)
        intent["hyp_turn"] = intent["turn"]
        try:
            raw = self._call(intent, "hypotheses", HYPOTHESIS_INSTRUCTIONS, payload,
                             hypothesis_schema(tuple(payload["registry_values"])))
            hypotheses, warnings = validate_hypotheses(raw, payload, self.bridge.registry)
        except Exception:
            intent["warnings"] = (intent["warnings"] + ["hypotheses_unavailable"])[-50:]
            if selection is None:
                intent["fea_signature"] = ""  # retry on the next turn; a failed refresh keeps the old space
            return {"intent": intent}
        if selection is not None and not hypotheses:
            return {"intent": intent}  # an empty refresh never wipes the current exploration space
        intent["hypotheses"] = hypotheses
        intent["warnings"] = (intent["warnings"] + warnings)[-50:]
        if structured.on(intent):
            structured.absorb_hypotheses(intent, hypotheses)
        return {"intent": intent}

    @staticmethod
    def _route(state: GraphState) -> str:
        intent = state["intent"]
        if intent.get("interaction_only") or intent["pending_error"] or intent["event"]["type"] == "save":
            return "hold"
        if intent.pop("rewind_failed", False):
            return "hold"
        if intent.get("rewind"):
            return "retrieve"  # the restored screen is published again as the current set
        if intent.get("compare_mode"):
            return GraphEngine._route_core(intent)
        if intent["event"]["type"] == "answer" and not intent.get("answer_changed"):
            return "hold"  # unsure / skip / switch / an invalid answer keeps the grid
        if (intent["event"]["type"] == "adjust" and intent["event"].get("action") in GraphEngine.PANEL_ACTIONS
                and not it.panel(intent)):
            return "hold"  # ADR 0025: an edit B/L1 has no panel for changes nothing
        if intent["event"]["type"] == "adjust" and intent["event"].get("action") in (
                "reason", "reason_skip", "novelty_no", "taste_no", "shortlist_remove", "visual_remove", "set_base",
                "confirm", "hyp_drop"):
            return "hold"  # a liked-axis answer, a "no" or a shortlist removal keeps the grid
        if intent['event']['type'] == 'adjust' and intent['event'].get('action') in understanding.ACTIONS:
            return 'hold'
        if (intent["event"]["type"] == "adjust" and intent["event"].get("action") in GraphEngine.PANEL_ACTIONS
                and grid_plan.ui_mode() == "chat"):
            return "hold"  # the panel's search button sends the edited conditions
        return GraphEngine._route_core(intent)

    @staticmethod
    def _route_core(intent: dict[str, Any]) -> str:
        if structured.on(intent):  # a later word replaces an earlier one in the state, so required items cannot clash
            return "retrieve" if intent["targets"] and not intent.get("not_ready") else "ask_clarify"
        return it.route(intent)

    def _ask_clarify(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        if intent.get("not_ready"):  # ADR 0030 L2: fail loudly instead of running without the visual complement
            intent["route_question"] = structured.NOT_READY
            intent["outcome"] = "question"
            return {"intent": intent}
        intent["route_question"] = it.hard_conflict(intent) or "어떤 옷을 찾고 있는지 알려주세요."
        intent["outcome"] = "question"
        return {"intent": intent}

    def _retrieve(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        if intent.get('browse_more'):
            return {'intent': intent}
        if it.condition(intent) == "B":
            return {"intent": intent}
        if structured.on(intent):
            intent["pool_sizes"] = {t["target_id"]: len(structured.eligible(intent, self._products(intent), t["target_id"]))
                                    for t in intent["targets"]}
            return {"intent": intent}
        intent["pool_sizes"] = {t["target_id"]: len(grid_plan.eligible(self._products(intent), t["target_id"], intent,
                                                                       it.scope_of(intent))[0]) for t in intent["targets"]}
        return {"intent": intent}

    def _plan_probe(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        scope = it.scope_of(intent)
        turn = intent["turn"] + 1
        products = self._products(intent)
        if intent.get("rewind"):
            views = {(v["product_id"], v["target_id"]): v for v in products if v["image_id"]}
            last = intent["last_grid"]
            cards = [{**views[(c["product_id"], c["target_id"])], "slot": c["slot"]} for c in last["cards"]
                     if (c["product_id"], c["target_id"]) in views]
            intent["planned"] = {"status": "results" if cards else "no_results", "cards": cards, "exposures": {},
                                 "pool_sizes": {}, "shortage": False, "compare": bool(last.get("compare")), "replay": True}
            intent["outcome"] = "grid" if cards else "no_results"
            return {"intent": intent}
        if intent.get("compare_mode"):
            intent["planned"] = grid_plan.shortlist_grid(products, intent)
            intent["outcome"] = "grid" if intent["planned"]["status"] == "results" else "no_results"
            return {"intent": intent}
        if it.condition(intent) == "B":
            try:
                plan = baseline.plan(products, intent)
            except StyleMateError as error:
                intent["notices"].append({"kind": "say", "text": error.message})
                plan = {"status": "no_results", "cards": []}
            intent["planned"] = plan
            intent["anchor"] = None
            intent["all_bad"] = False
            intent["outcome"] = "grid" if plan["status"] == "results" else plan["status"]
            return {"intent": intent}
        if structured.on(intent) and intent.get("dialogue_issue") and not any(c.get("axis") for c in intent.get("turn_changes", [])):
            intent["route_question"] = intent["dialogue_issue"]
            intent["outcome"], intent["planned"] = "question", None
            if intent.get("ask"):
                self._chat_mark(intent, intent["ask"]["question_id"], {"choice": "closed"})
                intent["ask"] = None
            return {"intent": intent}
        if structured.on(intent) and intent.get("study_requeue"):
            hooks = self._visual_hooks(intent, products)
            question = structured.rephrase_unknown(intent, products, self._labels(), hooks.get("visual"))
            if question:
                if hooks:
                    intent["study_visual"] = hooks["notes"]
                    self._note_siglip(intent, hooks["used"], model=hooks["model"])
                intent["ask"], intent["planned"], intent["outcome"] = question, None, "question"
                structured.note_screen(intent, 0)
                return {"intent": intent}
        if structured.on(intent):  # ADR 0030 L1/L2: the screen comes straight from the evidence state
            plan = structured.continue_search(intent, products) if intent.get('browse_more') else None
            hooks = {}
            if plan is None:
                if not intent.get('browse_more'):
                    self._read_situation(intent)  # L1/L2 shared: what the situation suggests (system readings)
                    self._read_feelings(intent, products)  # L1/L2 shared visual core
                elif not intent.get('anchor'):
                    # Old checkpoints / edited panels have no valid queue. Rebuild once around the visible
                    # direction, without treating those photos as likes, observations or user references.
                    members = (intent.get('last_grid') or {}).get('cards', [])
                    if members:
                        intent['anchor'] = dict(members[0], group=deepcopy(members), strong=True)
                hooks = self._visual_hooks(intent, products)
                plan = structured.plan(intent, products, turn, f"{intent['request_id']}:{turn}", hooks)
                structured.remember_search(intent, plan)
                if intent.get('browse_more'):
                    plan = structured.continue_search(intent, products)
            if hooks:
                intent["study_visual"] = hooks["notes"]
                self._note_siglip(intent, hooks["used"], model=hooks["model"])
            intent["planned"] = plan
            intent["anchor"] = None
            intent["outcome"] = "grid" if plan["status"] == "results" else plan["status"]
            intent["shortage"] = plan["shortage"]
            if not intent.get('browse_more'):
                dialogue.refresh_requirements(intent, plan["cards"], hooks.get("visual"))
                # Requirement verification may update evidence metadata after ranking.
                structured.remember_search(intent, plan)
            if plan["shortage"]:
                notice = (f"현재 조건에서 새로 볼 수 있는 상품이 {len(plan['cards'])}벌 남았어요." if plan["cards"]
                          else "현재 조건에서 아직 보지 않은 상품이 없어요. 후보함을 비교하거나 조건을 바꿔 볼 수 있어요.")
                intent["notices"].append({"kind": "say", "text": notice})
            if plan["status"] != "results" and intent.get("ask"):
                self._chat_mark(intent, intent["ask"]["question_id"], {"choice": "closed"})
                intent["ask"] = None
            return {"intent": intent}
        image_score = None
        if self.vision is not None and grid_plan.ui_mode() == "chat":
            products, image_score = self._vision_terms(intent, products)
        plan = grid_plan.plan_grid(products, intent["targets"], intent, scope, turn,
                                   seed=f"{intent['request_id']}:{turn}", anchor=intent["anchor"],
                                   kept=grid_plan.kept_products(products, intent), image_score=image_score)
        intent["planned"] = plan
        intent["anchor"] = None
        intent["all_bad"] = False
        intent["outcome"] = "grid" if plan["status"] == "results" else plan["status"]
        return {"intent": intent}

    def _visual_hooks(self, intent: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
        """L2's visual complement for the structured core (vision.py). L1 has none: SigLIP is not loaded or called.
        Built once per state version, so the screen and its question read the same verdicts."""
        vision = self.vision_for(intent) if structured.on(intent) else None
        if vision is None:
            return {}
        from . import vision as vision_mod
        key = (intent["request_id"], intent["turn"], (intent.get("preferences") or {}).get("seq"),
               tuple(s["product_id"] for s in intent.get("shortlist", []) if not s.get("storage_only")),
               tuple((intent.get("refinement") or {}).get("product_ids", [])),
               tuple(m["product_id"] for m in ((intent.get("anchor") or {}).get("group") or [intent["anchor"]] if intent.get("anchor") else [])))
        if self._hooks[0] != key:
            self._hooks = (key, vision_mod.complement(vision, intent, products))
        return self._hooks[1]

    def _note_siglip(self, intent: dict[str, Any], paths: list[str], **detail: Any) -> None:
        """Which SigLIP paths really ran this turn (ADR 0030: the L2 treatment is this bundle, logged per path)."""
        if not paths:
            return
        counts = intent.setdefault("siglip_paths", {})
        for path in sorted(set(paths)):
            counts[path] = counts.get(path, 0) + 1
        questions.log(intent, {"turn": intent["turn"], "event": "siglip", "paths": sorted(set(paths)), **detail})
        study.log(intent, {"event": "siglip", "paths": sorted(set(paths))})

    def _check_ready(self, intent: dict[str, Any]) -> None:
        """L2 start check: every catalog photo of the request needs its vector and the text encoder must be there.
        A missing one stops the task; it is never run as an L1-like session recorded as L2."""
        if it.condition(intent) not in conditions.PROFILES or not conditions.profile(it.condition(intent)).vision \
                or not structured.on(intent):
            return
        from . import vision as vision_mod
        catalog, embedded, encoder = vision_mod.coverage(self.vision_for(intent), self._products(intent))
        problems = conditions.readiness(it.condition(intent), catalog=catalog, embedded=embedded, text_encoder=encoder)
        intent["not_ready"] = problems
        if problems:
            questions.log(intent, {"turn": intent["turn"], "event": "not_ready", "problems": problems})
            study.log(intent, {"event": "not_ready", "problems": problems})

    def _read_situation(self, intent: dict[str, Any]) -> None:
        """P01 fix ③: read the request's situation once per situation (temperature 0, versioned prompt), check it
        against the dictionary and store it as system readings below every user condition. A changed situation
        replaces the earlier readings; a failed call leaves the screen as it was (no reading, logged)."""
        from . import situation_reading as sr
        if not intent.get("situations"):
            return
        key = list(sr.situation_key(intent))
        done = intent.get("situation_reading") or {}
        if done.get("key") == key and done.get("prompt_version") == sr.PROMPT_VERSION:
            return
        if done:
            sr.retire(intent)
        record = {"key": key, "prompt_version": sr.PROMPT_VERSION, "model": getattr(getattr(getattr(self.bridge, "s", None), "gateway", None), "model", None),
                  "turn": intent["turn"], "targets": {}}
        for target in intent["targets"]:
            tid, garment = target["target_id"], target["garment_type"]
            payload = sr.payload(intent, garment, self.bridge.registry)
            try:
                raw = self._call(intent, "situation_reading", sr.INSTRUCTIONS, payload, sr.schema(), deterministic=True)
            except StyleMateError as error:
                questions.log(intent, {"turn": intent["turn"], "event": "situation_reading", "ok": False,
                                       "target_id": tid, "error": error.code})
                continue
            reading, dropped = sr.validate(raw, payload["allowed"])
            new = sr.apply(intent, tid, reading, f"situation:{sr.digest(reading)}")
            record["targets"][tid] = {"reading": reading, "hypotheses": new}
            questions.log(intent, {"turn": intent["turn"], "event": "situation_reading", "ok": True, "target_id": tid,
                                   "prompt_version": sr.PROMPT_VERSION, "reading": reading, "dropped": dropped,
                                   "hypotheses": new})
            if dropped:
                questions.log(intent, {"turn": intent["turn"], "event": "situation_reading_dropped", "target_id": tid,
                                       "dropped": dropped})
        intent["situation_reading"] = record

    def _read_feelings(self, intent: dict[str, Any], products: list[dict[str, Any]]) -> None:
        """L2 "feeling" path: a said feeling is read once from the PI of the photos that look most like it. The
        reading is an unconfirmed hypothesis (source siglip_feeling); the question loop may ask about it."""
        vision = self.vision_for(intent)
        if vision is None:
            return
        from . import preferences
        from . import vision as vision_mod
        state, sc = preferences.ensure(intent), structured.scope(intent)
        done = intent.setdefault("siglip_read", [])
        for target in intent["targets"]:
            tid = target["target_id"]
            pool = None
            for bucket in structured.SETTLED:
                for item in preferences.active(state, bucket, tid, sc, kind="feeling"):
                    if item["id"] in done or not item.get("en"):
                        continue
                    done.append(item["id"])
                    pool = pool if pool is not None else structured.eligible(intent, products, tid)
                    skip = set(NON_HYPOTHESIS_AXES) | set(questions.TEXT_ONLY_AXES) | preferences.known_axes(state, tid, sc)
                    readings = vision_mod.feeling_readings(vision, pool, item["en"], skip, conditions.VISUAL)
                    allowed = dialogue.reading_axes(intent, item.get('quote') or '')
                    if allowed is not None:
                        readings = [r for r in readings if r['axis'] in allowed]
                    new = [preferences.suppose(state, target_id=tid, axis=r["axis"], values=[r["value"]],
                                               source="siglip_feeling", evidence=[item["id"]], fea_ref=item["id"],
                                               quote=item["quote"], scope=item.get("scope") or {}, turn=intent["turn"])
                           for r in readings]
                    if readings:
                        self._note_siglip(intent, ["feeling"], model=vision.model, feeling=item["id"], readings=readings,
                                          hypotheses=[n for n in new if n])

    def _guess_style(self, intent: dict[str, Any], fresh: list[dict[str, Any]]) -> None:
        """L2 "no_common_pi" path: two or more picks of one item that share no PI value get the Style word closest
        to their photos as an unconfirmed hypothesis (source siglip_style). It is not the reason they were picked."""
        vision = self.vision_for(intent)
        if vision is None or not fresh:
            return
        from . import preferences
        from . import vision as vision_mod
        target = fresh[0]["target_id"]
        same = [c for c in fresh if c["target_id"] == target]
        if len(same) < conditions.VISUAL["style_min_picks"]:
            return
        if set.intersection(*[{(a, v) for a, vals in (c.get("facts") or {}).items() for v in vals} for c in same]):
            return
        state, sc = preferences.ensure(intent), structured.scope(intent)
        if "Style" in preferences.known_axes(state, target, sc):
            return
        views = {(p["product_id"], p["target_id"]): p for p in self._products(intent)}
        styles = sorted({v for p in views.values() if p["target_id"] == target for v in p["facts"].get("Style") or []})
        value = vision_mod.style_guess(vision, [views[(c["product_id"], target)] for c in same
                                                if (c["product_id"], target) in views], styles)
        if value is None:
            return  # no clear winner: the selection stays an observation
        selection = next((o["id"] for o in reversed(state["observations"]) if o["kind"] == "selection"), None)
        refs = (intent.get("refinement") or {}).get("product_ids", [])
        evidence = [f"product:{pid}" for pid in refs] if refs else ([selection] if selection else [])
        new = preferences.suppose(state, target_id=target, axis="Style", values=[value], source="siglip_style",
                                  evidence=evidence, scope={}, turn=intent["turn"])
        self._note_siglip(intent, ["no_common_pi"], model=vision.model, value=value, hypothesis=new,
                          products=[c["product_id"] for c in same])

    # Weights of the image terms in the converge score (가정, ADR 0026): a "비슷한 옷 보기" anchor dominates, the
    # picks' look nudges, a visual condition the image contradicts pushes down (unsure: a little).
    ANCHOR_IMAGE, ANCHOR_IMAGE_SOFT, PICKS_IMAGE = 10.0, 2.0, 2.0
    VISUAL_MISS, VISUAL_UNSURE = 3.0, 1.0

    def _vision_terms(self, intent: dict[str, Any], products: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Any]:
        """Image similarity and visual-condition verdicts for this turn's ranking (chat, SigLIP2 vectors)."""
        from . import vision as vision_mod
        v = self.vision
        by_key = {(p["product_id"], p["target_id"]): p for p in products}
        anchor = intent.get("anchor")
        members = (anchor.get("group") or [anchor]) if anchor else []
        anchor_vec = v.centroid([by_key[(a["product_id"], a["target_id"])] for a in members
                                 if (a["product_id"], a["target_id"]) in by_key]) if anchor else None
        anchor_w = self.ANCHOR_IMAGE if anchor and anchor.get("strong") else self.ANCHOR_IMAGE_SOFT
        picks = [by_key[(s["product_id"], s["target_id"])] for s in intent.get("shortlist", [])[-4:]
                 if (s["product_id"], s["target_id"]) in by_key]
        picks_vec = v.centroid(picks)
        penalty: dict[str, float] = {}
        drop: set[str] = set()
        for condition in intent.get("visual_conditions", []):
            pool = [p for p in products if condition["target_id"] in (None, p["target_id"])]
            present, absent = vision_mod.visual_prompts(condition)
            verdicts = v.verdicts(pool, present, absent)
            if verdicts is None:  # no text encoder: the condition stays a chip, the ranking ignores it
                condition["status"] = "unchecked"
                continue
            wrong = vision_mod.NO if condition["direction"] == "present" else vision_mod.YES
            misses = {pid for pid, verdict in verdicts.items() if verdict == wrong}
            if condition["strength"] == "must" and len(misses) < len({p["product_id"] for p in pool}):
                drop |= misses  # 꼭: what the image contradicts leaves the pool
            else:
                for pid in misses:
                    penalty[pid] = penalty.get(pid, 0.0) + self.VISUAL_MISS
            for pid, verdict in verdicts.items():
                if verdict == vision_mod.UNSURE:
                    penalty[pid] = penalty.get(pid, 0.0) + self.VISUAL_UNSURE
            condition["status"] = "checked"
            questions.log(intent, {"turn": intent["turn"], "event": "visual_check", "target": condition["target"],
                                   "model": v.model, "dropped": len(misses) if condition["strength"] == "must" else 0,
                                   "verdicts": {k: sum(1 for x in verdicts.values() if x == k)
                                                for k in (vision_mod.YES, vision_mod.NO, vision_mod.UNSURE)}})
        if drop:
            products = [p for p in products if p["product_id"] not in drop]
        # Proposed ADR 0027: said feeling + picked + passed photos as one standardized vibe score, in place of the
        # raw picks cosine (off in the ADR 0025 study conditions and with STYLEMATE_VIBE=off).
        vibe_on = vibe.enabled(intent)
        vibe_scores: dict[tuple[str, str], float] = {}
        if vibe_on:
            vibe_scores, summary = vibe.rank(v, intent, products)
            intent.setdefault("vibe", {"text": [], "neg": []})["summary"] = summary

        def score(product: dict[str, Any]) -> float:
            total = -penalty.get(product["product_id"], 0.0)
            if anchor_vec is not None:
                total += anchor_w * (v.cosine(product, anchor_vec) or 0.0)
            if vibe_on:
                total += vibe.WEIGHT * vibe_scores.get((product["product_id"], product["target_id"]), 0.0)
            elif picks_vec is not None:
                total += self.PICKS_IMAGE * (v.cosine(product, picks_vec) or 0.0)
            return total
        if vibe_scores:  # four cards are four looks, not one shirt in four colours (grid skips it on 비슷한 옷 보기)
            score.diversity = lambda ranked, totals, need: vibe.diverse_order(v, ranked, totals, need)
        return products, score

    def _describe_selection(self, intent: dict[str, Any], picked: list[dict[str, Any]]) -> None:
        """Phase 4 describe_selection without a question (2026-12-01): two or more picks that share no PI value get
        the closest Style word to their images' centroid as a guess in the panel (confirm or drop there)."""
        from . import vision as vision_mod
        if self.vision is None or len(picked) < 2:
            return
        target = picked[0]["target_id"]
        same = [c for c in picked if c["target_id"] == target]
        shared = set.intersection(*[{(a, v) for a, vals in (c.get("facts") or {}).items() for v in vals} for c in same])
        if shared:
            return
        views = {(p["product_id"], p["target_id"]): p for p in self._products(intent)}
        centroid = self.vision.centroid([views[(c["product_id"], c["target_id"])] for c in same
                                         if (c["product_id"], c["target_id"]) in views])
        scope = it.scope_of(intent)
        known = {v for h in intent["hypotheses"] if h["target_id"] == target and h["axis"] == "Style" for v in h["values"]}
        styles = sorted({v for p in views.values() if p["target_id"] == target for v in p["facts"].get("Style") or []})
        words = {s: vision_mod.style_prompt(s) for s in styles
                 if s not in known and scoring.score_key(target, scope, "Style", s) not in intent["excluded"]}
        value = self.vision.closest_word(centroid, words)
        if value is None:
            return
        intent["hypotheses"].append({"id": f"h{len(intent['hypotheses']) + 1}", "target_id": target, "fea_keys": [],
                                     "axis": "Style", "values": [value], "reason": "고르신 옷들의 사진에서 본 분위기",
                                     "source": "image"})
        questions.log(intent, {"turn": intent["turn"], "event": "describe_selection", "model": self.vision.model,
                               "value": value, "products": [c["product_id"] for c in same]})

    def _compose_turn(self, state: GraphState) -> dict[str, Any]:
        result = self._compose_core(state)
        if result['intent'].get('browse_more'):
            intent = result['intent']
            if not intent.get('pending_error'):
                count = len((intent.get('last_grid') or {}).get('cards', [])) if intent.get('outcome') == 'grid' else 0
                text = (f'같은 조건과 추천 방향으로 아직 보지 않은 옷 {count}벌을 더 골랐어요.' if count
                        else '같은 조건과 추천 방향에서 아직 보지 않은 후보가 더 없어요.')
                if count < grid_plan.grid_size():
                    text += ' 조건을 넓히지 않고 남은 후보만 보여드려요.' if count else ' 원하는 조건을 바꾸거나 후보함의 옷을 다시 볼 수 있어요.'
                intent['notices'] = [{'kind': 'say', 'text': text}]
            self._record_chat(intent)
            return result
        self._result_sentences(result["intent"])
        if structured.on(result["intent"]):
            dialogue.explain(result["intent"])
            note = result["intent"].pop("focus_note", None)
            if note and result["intent"].get("outcome") == "grid":
                cards = len((result["intent"].get("last_grid") or {}).get("cards", []))
                result["intent"].setdefault("notices", []).insert(
                    0, {"kind": "focus", "text": structured.focus_sentence(note, cards, grid_plan.grid_size())})
        self._record_chat(result["intent"])
        return result

    # ---- chat transcript (Phase 3, 채팅_UI_명세) ----------------------------------------------------------
    CHAT_LIMIT = 150
    ANSWER_WORDS = {"unsure": "잘 모르겠어요", "skip": "건너뛸게요", "neither": "다 아니에요"}

    @staticmethod
    def _chat_mark(intent: dict[str, Any], question_id: str, answer: dict[str, Any]) -> None:
        for entry in intent.get("chat", []):
            if entry.get("question_id") == question_id and entry.get("answer") is None:
                entry["answer"] = answer

    def _chat_answer(self, intent: dict[str, Any], question: dict[str, Any], answer: dict[str, Any]) -> None:
        choice = answer["choice"]
        if choice == "switch":
            return  # the same question comes back in the other mode; _record_chat refreshes its bubble
        labels = [o["label"] for o in question["options"] if o["id"] in (answer.get("option_ids") or [])]
        strengths = answer.get("strengths") or {}
        if question["mode"] == "reason_chips" and labels and question.get("strengths"):  # chat chips have no strength
            words = {"only": "꼭", "more": "있으면 좋아요"}
            labels = [f"{o['label']} ({words.get(strengths.get(o['id'], 'more'))})" for o in question["options"]
                      if o["id"] in answer["option_ids"]]
        text = ", ".join(labels) if choice == "options" else self.ANSWER_WORDS.get(choice, choice)
        self._chat_mark(intent, question["question_id"], {"choice": choice, "option_ids": list(answer.get("option_ids") or []),
                                                          "strengths": dict(strengths)})
        intent.setdefault("chat_in", {})["answer"] = text

    def _set_base(self, intent: dict[str, Any], product_id: str, scope: str) -> None:
        ask = intent.get("ask")
        if not ask or ask["mode"] != "relative_adjust" or product_id not in {c["product_id"] for c in ask.get("base_choices", [])}:
            return
        view = next((v for v in self._products(intent) if v["product_id"] == product_id and v["target_id"] == ask["target_id"]), None)
        if view is None:
            return
        pools, fixed, _, _ = self._question_inputs(intent)
        candidate = {"id": f"{ask['target_id']}:relative", "target_id": ask["target_id"], "axis": None, "kind": "reactive",
                     "trigger": "near_match", "values": [], "reason": "more", "fixed": fixed.get(ask["target_id"], []),
                     "scales": self._scales(), "choices": ask["base_choices"],
                     "base": {k: view.get(k) for k in ("product_id", "target_id", "image_id", "image_version", "facts", "v3")}}
        built = questions.MODES["relative_adjust"]["build"](candidate, pools.get(ask["target_id"], []), self._labels())
        if built:
            intent["ask"] = ask | {"options": built["options"], "base": built["base"]}
            questions.log(intent, {"turn": intent["turn"], "event": "set_base", "question_id": ask["question_id"],
                                   "product_id": product_id})

    def _record_chat(self, intent: dict[str, Any]) -> None:
        if not intent.pop("chat_fresh", False):
            return
        chat = intent.setdefault("chat", [])
        said = intent.pop("chat_in", None) or {}
        tag = intent["event"].get("command_id") or f"auto-{intent['turn']}"
        views = {(v["product_id"], v["target_id"]): v for v in self._products(intent)}
        by_product = {pid: v for (pid, _), v in views.items()}
        if said.get("text") or said.get("picks") or said.get("answer") or said.get("all_bad") or said.get("similar") or said.get("references"):
            user = {"id": f"u-{tag}", "role": "user", "text": said.get("text"), "answer": said.get("answer"),
                    "picks": list(said.get("picks") or []), "all_bad": bool(said.get("all_bad"))}
            if said.get("comparison_basis"):
                user["comparison_basis"] = dict(said["comparison_basis"])
            if said.get("similar"):
                user["similar"] = [{"product_id": pid, "image_id": (by_product.get(pid) or {}).get("image_id"),
                                    "image_version": (by_product.get(pid) or {}).get("image_version")} for pid in said["similar"]]
            if said.get("references"):
                user["references"] = said["references"]
            chat.append(user)
        ask = intent.get("ask")
        grid = intent["last_grid"] if intent.get("outcome") == "grid" else None
        notices = [dict(n) for n in intent.get("notices", [])]
        if said.get("similar") and grid and grid["set_id"] not in {e.get("set_id") for e in chat}:
            notices.insert(0, {"kind": "say", "text": "체크하신 옷과 비슷한 옷을 모아 봤어요."})
        entry: dict[str, Any] = {"id": f"l-{tag}", "role": "lumi", "notices": notices}
        if intent.get('browse_more'):
            entry['continuation'] = True
        moved = False
        if grid and grid["set_id"] in {e.get("set_id") for e in chat}:
            # No new set (skip, "모르겠어요", 건너뛰기): the cards that waited under the question move below this answer.
            waiting = next(e for e in chat if e.get("set_id") == grid["set_id"])
            if waiting.get("hidden_by_ask") and not ask and said:
                # Its sentences stay where they were said (above the question); only the cards move.
                entry |= {k: waiting.pop(k) for k in ("kind", "set_id", "cards") if k in waiting} | {"hidden_by_ask": False}
                waiting.pop("hidden_by_ask", None)
                if not (waiting.get("notices") or waiting.get("text") or waiting.get("empty")):
                    chat.remove(waiting)
                moved = True
        if grid and not moved and grid["set_id"] not in {e.get("set_id") for e in chat}:
            cards = []
            for card in grid["cards"]:
                view = views.get((card["product_id"], card["target_id"])) or {}
                cards.append({"candidate_id": card["candidate_id"], "product_id": card["product_id"], "target_id": card["target_id"],
                              "slot": card["slot"], "image_id": view.get("image_id"), "image_version": view.get("image_version"),
                              # published cards carry no v3 scores; the product view does ("이것보다 ~" check)
                              "why": self._card_why(intent, card | {"v3": view.get("v3")}, bool(said.get("similar"))),
                              "facts": {a: list(v) for a, v in (card.get("facts") or {}).items() if a in ("Type", "Style", "Fit", "Tone", "Color", "Length", "Texture")}})
            if structured.on(intent):
                dialogue.compact_card_reasons(intent, cards, notices)
            entry |= {"kind": "compare" if grid.get("compare") else "cards", "set_id": grid["set_id"], "cards": cards,
                      # one thing to answer per screen: an open question (any mode) takes the place of the cards
                      "hidden_by_ask": bool(ask and not grid.get("compare"))}
        if intent.get("route_question"):
            entry["text"] = intent["route_question"]
        if intent.get("outcome") in ("no_results", "hidden_empty"):
            entry["empty"] = intent["outcome"]
        if entry.get("cards") or entry["notices"] or entry.get("text") or entry.get("empty"):
            chat.append(entry)
        if ask:
            open_entry = next((e for e in chat if e.get("question_id") == ask["question_id"]), None)
            if open_entry is None:
                chat.append({"id": f"q-{ask['question_id']}", "role": "lumi", "kind": "ask", "question_id": ask["question_id"],
                             "ask": questions.public(ask), "answer": None})
            elif open_entry.get("answer") is None:
                open_entry["ask"] = questions.public(ask)  # switched mode or a new base
        intent["chat"] = chat[-self.CHAT_LIMIT:]

    WHY_AXES = ("Type", "Fit", "Tone", "Color", "Length", "Texture", "Pattern", "Style", "Fabric")

    @staticmethod
    def _card_why(intent: dict[str, Any], card: dict[str, Any], similar: bool) -> str | None:
        """One short line tying a card to what the user said or did (no new computation: the same state that ranked it).

        Each line names where its reason came from, never a score whose source is unknown (2026-12-01: a typed
        "좀 더 어두운 색감" moved Tone scores and was shown as "자주 고르신 어두운 톤"). Order: a named value >
        a word's reading > a "이것보다 ~" move > an answered value > a value most picks share > the similar anchor >
        the vibe score (proposed ADR 0027: a said feeling, or the picked photos).
        """
        if it.condition(intent) == "B":
            return next((r['reason'] for r in (intent.get('baseline') or {}).get('recommendations', [])
                         if r['product_id'] == card['product_id']), None)
        if card.get("slot") == "kept":
            return None
        if structured.on(intent):
            return structured.why(intent, card, similar)
        facts = card.get("facts") or {}
        tid = card["target_id"]
        scope = it.scope_of(intent)

        def has(axis: str, value: str) -> bool:
            return value in (facts.get(axis) or [])

        for wish in intent.get("wishes", []):
            if wish.get("origin") != "explicit" or wish.get("polarity") != "prefer" or wish["target_id"] not in (None, tid):
                continue
            for b in wish["pi"]:
                hit = next((v for v in b["values"] if has(b["feature"], v)), None)
                if hit:
                    return f"말씀하신 {value_label(b['feature'], hit)}"
        quotes = {n["key"]: n.get("quote") for n in intent.get("fea_needs", [])}
        for h in intent.get("hypotheses", []):
            term = next((quotes[k] for k in h.get("fea_keys", []) if quotes.get(k)), None)
            hit = next((v for v in h["values"] if has(h["axis"], v)), None) if h["target_id"] == tid else None
            if term and hit and scoring.score_key(tid, scope, h["axis"], hit) not in intent.get("excluded", []):
                return f"‘{term}’ → {value_label(h['axis'], hit)}"
        for t in intent.get("v3_targets", []):
            if t["target_id"] != tid or not t.get("said") or t.get("base") is None:
                continue
            score = questions.v3_score(card, t["axis"])
            if score is not None and (score - t["base"]) * t["direction"] > 0:
                return f"‘{t['said']}’ 반영"
        chosen = [p["key"] for p in intent.get("pinned", [])] + list(intent.get("confirmed", []))
        for key in chosen:
            t, _, axis, value = scoring.split_key(key)
            if t == tid and has(axis, value):
                return f"확인하신 {value_label(axis, value)}"
        picks = [h["facts"] for h in intent.get("pick_history", []) if h["target_id"] == tid]
        if len(picks) >= 2:  # a value at least two picked products share (counted from the picks themselves)
            shared = [(sum(v in (p.get(axis) or []) for p in picks), axis, v) for axis, values in facts.items()
                      if axis in GraphEngine.WHY_AXES for v in values]
            best = max(shared, default=(0, "", ""))
            if best[0] >= 2:
                return f"고르신 옷에 많던 {value_label(best[1], best[2])}"
        if similar:
            return "체크한 옷과 비슷해요"
        summary = (intent.get("vibe") or {}).get("summary") or {}
        if card["product_id"] in summary.get("top", []) and card.get("target_id") == summary.get("target_id"):
            quote = summary.get("quote")  # proposed ADR 0027: the vibe score put this card here
            return f"‘{quote}’ 느낌" if summary.get("lead") == "text" and quote else "고르신 옷들과 느낌이 비슷해요"
        return None

    def _result_sentences(self, intent: dict[str, Any]) -> None:
        """Sentences that depend on what code found are code templates (agent-pipeline 결정 사항)."""
        notices = intent.setdefault("notices", [])
        grid = intent["last_grid"] if intent.get("outcome") == "grid" else None
        fresh = grid and intent["event"].get("command_id") and not grid.get("compare")
        note = intent.pop("critique_note", None)
        if note:
            found = False
            if fresh:
                views = {(v["product_id"], v["target_id"]): v for v in self._products(intent)}
                for card in grid["cards"]:
                    if card["slot"] == "kept" or card["product_id"] == note["base_product_id"] or card["target_id"] != note["target_id"]:
                        continue
                    score = questions.v3_score(views.get((card["product_id"], card["target_id"])), note["axis"])
                    if score is not None and (score - note["base"]) * note["direction"] > 0:
                        found = True
                        break
            notices.append({"kind": "critique", "text": ag.critique_sentence(note["axis"], note["direction"], found, note["kind"]),
                            "found": found})
        intent.pop('panel_applied', None)  # older checkpoints may carry this; edits no longer emit dialogue
        quotes = intent.pop("impression_note", None)
        if quotes and fresh:
            notices.insert(0, {"kind": "impression", "text": ag.impression_sentence(quotes), "quotes": list(quotes)})
        # ADR 0030: three different products in the shortlist complete a research task. The user may go on.
        if (it.condition(intent) and not intent.get("study_done") and conditions.study_done(intent.get("shortlist", []))):
            intent["study_done"] = True
            notices.append({"kind": "say", "text": structured.DONE_NOTICE})
            study.log(intent, {"event": "shortlist_done", "product_ids": [s["product_id"] for s in intent["shortlist"]][:3]})

    def _compose_core(self, state: GraphState) -> dict[str, Any]:
        intent = deepcopy(state["intent"])
        plan = intent.pop("planned", None)
        if intent["pending_error"]:
            intent["outcome"] = "pending"
            return {"intent": intent}
        if plan and plan["status"] == "results":
            command_id = intent["event"].get("command_id") or f"auto-{intent['request_id']}-{intent['turn'] + 1}"
            try:
                published = self.bridge.publish(intent["request_id"], command_id, intent["turn"] + 1, plan)
            except StyleMateError as error:
                intent["outcome"] = "stale" if error.code in ("stale_context", "request_closed", "not_found") else "error"
                return {"intent": intent}
            intent["turn"] += 1
            old_set = (intent.get("last_grid") or {}).get("set_id")
            intent["last_grid"] = published
            intent["panel_dirty"] = False
            if plan.get("replay"):
                # Rewind: the same cards under a new set; the restored bubble points at it, the open question stays.
                ids = {(c["product_id"], c["target_id"]): c["candidate_id"] for c in published["cards"]}
                for entry in intent.get("chat", []):
                    if entry.get("set_id") == old_set:
                        entry["set_id"] = published["set_id"]
                        for card in entry.get("cards", []):
                            card["candidate_id"] = ids.get((card["product_id"], card["target_id"]), card["candidate_id"])
                if plan.get("compare"):
                    published["compare"] = True
                intent.pop("rewind", None)
                return {"intent": intent}
            if not plan.get("compare"):  # products already shown are not recommended again (chat: picks live in the tray)
                if it.condition(intent):
                    intent["browse_seen"] = list(dict.fromkeys((intent.get("browse_seen") or [])
                        + intent.get("seen_products", []) + [c["product_id"] for c in published["cards"]]))
                seen = [p for p in intent.get("seen_products", []) if p not in {c["product_id"] for c in published["cards"]}]
                intent["seen_products"] = (seen + [c["product_id"] for c in published["cards"]])[-600:]
            if plan.get("compare"):
                published["compare"] = True
                return {"intent": intent}
            converge_ids = sorted(c["product_id"] for c in published["cards"] if c["slot"] == "converge")
            intent["top_history"] = (intent["top_history"] + [converge_ids])[-5:]
            intent["converged"] = grid_plan.converged(intent["top_history"], plan["shortage"])
            intent["shortage"] = plan["shortage"]
            if intent.get('browse_more'):
                intent['ask'] = None
                if structured.on(intent):
                    structured.note_screen(intent, len(published['cards']))
            elif structured.on(intent):
                self._structured_question(intent)
                intent["all_bad"] = False
            elif questions.loop_enabled() and it.asks(intent):  # ADR 0025 B: no hypothesis questions
                self._note_top(intent, published["cards"])
                # The look-alikes the user asked for are shown, not hidden under a new question.
                if not (intent.get("chat_in") or {}).get("similar"):
                    self._plan_question(intent)
        elif (questions.loop_enabled() and it.asks(intent) and intent["event"].get("type") == "answer" and not intent.get("ask")
              and intent.get("requeue") and intent["last_grid"] and not structured.on(intent)):
            self._plan_question(intent)  # "모르겠어요" re-asks the axis in an image mode right away
        if plan and not plan.get('compare') and not plan.get('replay'):
            intent['panel_search_pending'] = False  # the saved edits have now been used for an actual search
        return {"intent": intent}

    @staticmethod
    def _note_top(intent: dict[str, Any], cards: list[dict[str, Any]]) -> None:
        """3-mapping 9절: a picked product kept on screen two grids in a row is a "거의 맞음" base (1-modes 5번 "계속 유지")."""
        top = next((c for c in cards if c["slot"] == "kept"), None)
        history = (intent.get("top1_history", []) + [top["product_id"] if top else None])[-2:]
        intent["top1_history"] = history
        used = intent.setdefault("same_top_used", [])
        if top and len(history) == 2 and history[0] == history[1] and top["product_id"] not in used:
            used.append(top["product_id"])
            intent.setdefault("trigger", {}).setdefault("base", {"target_id": top["target_id"],
                                                                 "product_id": top["product_id"], "reason": "same_top"})

    def _structured_question(self, intent: dict[str, Any]) -> None:
        """ADR 0030 L1/L2: at most one question from the evidence state for the screen just published."""
        if intent.get("ask"):  # a new screen replaces an unanswered question
            questions.log(intent, {"turn": intent["turn"], "event": "ignored", "question_id": intent["ask"]["question_id"]})
            self._chat_mark(intent, intent["ask"]["question_id"], {"choice": "closed"})
            intent["ask"] = None
        text=(intent.get('chat_in') or {}).get('text') or ''
        axis=conversation.degree_request(text)
        if axis:
            products=self._products(intent)
            pool=[p for t in intent['targets'] for p in structured.eligible(intent,products,t['target_id'])]
            question=degree.build(intent,pool,axis,self.vision_for(intent))
            if question:
                intent['ask']=question
                questions.log(intent,{'event':'ask','turn':intent['turn'],'question_id':question['question_id'],
                    'mode':question['mode'],'candidate':{'kind':'degree','axes':[axis]},'decision':{'reason':'degree_requested','mode':question['mode']}})
                structured.note_screen(intent,len(intent['last_grid']['cards']))
                return
            intent['notices'].append({'kind':'clarification','text':'다른 조건이 가까우면서 정도를 비교할 수 있는 사진이 충분하지 않아요. 원하시는 범위를 말로 알려 주세요.'})
        preset = intent.pop("agent_ask", None)
        if free_talk.enabled():
            # final app: the first screen is just clothes, and LUMI never asks two screens in a row
            screens = intent["app_screens"] = intent.get("app_screens", 0) + 1
            if screens == 1 or intent.get("app_asked_screen") == screens - 1:
                structured.note_screen(intent, len(intent["last_grid"]["cards"]))
                intent.pop("study_reason", None)
                intent["show_hint"] = False
                return
        # A refinement is answered with results first. Old hypotheses wait for a later browsing turn.
        if not (intent.get("chat_in") or {}).get("similar") and questions.loop_enabled():
            products = self._products(intent)
            intent["ask"] = structured.plan_question(intent, products, self._labels(), preset,
                                                     self._visual_hooks(intent, products).get("visual"),
                                                     focus_current=dialogue.results_first(intent))
            if intent["ask"] and free_talk.enabled():
                intent["app_asked_screen"] = intent.get("app_screens", 0)
        intent.pop("study_reason", None)
        intent["show_hint"] = False
        structured.note_screen(intent, len(intent["last_grid"]["cards"]))

    def _plan_question(self, intent: dict[str, Any]) -> None:
        if intent.get("ask"):  # a new grid replaces an unanswered question; ASK_GAP keeps it from coming straight back
            questions.log(intent, {"turn": intent["turn"], "event": "ignored", "question_id": intent["ask"]["question_id"]})
            self._chat_mark(intent, intent["ask"]["question_id"], {"choice": "closed"})
            if intent["ask"].get("kind", "gap") == "gap":
                intent["ignored_turn"] = intent["turn"]
            intent["ask"] = None
        pools, fixed, products, scope = self._question_inputs(intent)
        preset = intent.pop("agent_ask", None)
        chooser = None
        if not intent.get("agent_turn") and self._agent_on():
            # A turn without text: the mode-choice model runs only when 2+ candidates or modes are allowed
            # (questions.choose returns early otherwise). A text turn already used its one agent call.
            def chooser(instructions: str, payload: dict[str, Any], schema: dict[str, Any]) -> Any:
                return self._call(intent, "choose", instructions, payload, schema)
        questions.RANKER.set(self._ranker(intent))
        intent["ask"] = questions.plan(intent, pools, fixed, self._labels(), products, scope, chooser, self._scales(), preset)
        if intent["ask"] and intent["ask"]["mode"] == "reason_chips":
            intent["reason_prompt"] = None  # one question per screen: the shared-value chips replace the F4 banner
            intent["clarify"] = None

    def _wait_user(self, state: GraphState) -> dict[str, Any]:
        from langgraph.types import interrupt
        event = interrupt({"request_id": state["intent"]["request_id"]})
        return {"event": event}
