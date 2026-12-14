"""Phase 3 chat screen over real HTTP/SQLite: synthetic lumi-pi-v5.1 tops, a scripted agent, no network.

Prints {"url"} and serves until stdin gets {"op": "close"}. The scripted agent reads only a few words so the
browser check can reach every question mode: "니트" names the Type (update_pi), "깔끔한" is an impression with
two Style readings (add_impression -> word question), "밝게" is a critique of the first product on screen.
"""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

os.environ["STYLEMATE_UI"] = "chat"

from stylemate_memory.app import ConsumerService  # noqa: E402
from stylemate_memory.consumer import make_server  # noqa: E402
from stylemate_memory.graph import agent as ag, baseline, conversation, talk  # noqa: E402
from stylemate_memory.model_io import FakeModelGateway  # noqa: E402
from stylemate_memory.registry import load_registry  # noqa: E402
from tests.consumer_browser_fixture import synthetic_image  # noqa: E402
from tests.test_agent import REQUEST, top, tool  # noqa: E402

COLORS = [(40, 44, 60), (150, 150, 150), (225, 220, 205), (120, 90, 70)]


class ChatScriptGateway(FakeModelGateway):
    model = "scripted-chat"
    agent = True

    def complete(self, instructions, payload, schema):
        if instructions == talk.INSTRUCTIONS:
            text=payload['user_said']
            return {'route':'search','message':'','suggest':'','garment':'Top' if '니트' in text else 'Outer','gender':None}
        if instructions in (conversation.REPLY_INSTRUCTIONS, conversation.APP_REPLY_INSTRUCTIONS):
            names=' · '.join(p['title'] for p in payload['products'])
            return {'message':names+'를 비교했어요.\n추정: 현재 목적과 함께 볼 수 있어요.\n확인 필요: 실제 착용감은 확인이 필요해요.'}
        if instructions == baseline.INSTRUCTIONS:
            return super().complete(instructions, payload, schema)
        if instructions in (ag.AGENT_INSTRUCTIONS, ag.STUDY_INSTRUCTIONS):  # L1/L2 use the study core's instructions
            text = " ".join(s["content"] for s in payload["sources"] if s["kind"] == "user_text")
            tools = []
            phrase='과하지 않게 귀여우면서 좀 어른스러운 느낌'
            if phrase in text:
                tools.append(tool('add_impression',target_id=None,quote=phrase,content=phrase,
                    fea=[{'category':'Expressive','subcategory':'Role','tag':'Working professional'}],
                    hypotheses=[],strength='soft',applies=REQUEST,en='a cute yet mature understated garment'))
            if '비치는 건 절대 싫어' in text:
                tools.append(tool('track_requirement',target_id=None,quote='비치는 건 절대 싫어',
                    dimension='fabric_opacity',summary='비침',polarity='avoid',verification='physical',terms=[],en=None))
            if '네이비' in text:
                tools.append(tool('update_pi',target_id=None,axis='Color',values=['Navy'],polarity='prefer',
                                  strength='soft',quote='네이비',content='네이비',applies=REQUEST,price=None))
            if "너무 화려하기보다" in text:
                quote='너무 화려하기보다'
                tools += [tool('add_visual_condition',target_id=None,target='화려하지 않은 디자인',direction='absent',strength='want',quote=quote,en='no busy loud prints or decoration'),
                          tool('add_impression',target_id=None,quote=quote,content='화려하지 않은 무드',fea=[{'category':'Expressive','subcategory':'Role','tag':'Working professional'}],hypotheses=[],strength='soft',applies=REQUEST,en='a plain understated garment')]
            if "단정함과 복실함의 경계" in text:
                quote='단정함과 복실함의 경계'
                tools += [tool('add_visual_condition',target_id=None,target=quote,direction='present',strength='want',quote=quote,en='a neat silhouette with a soft fuzzy surface'),
                          tool('add_impression',target_id=None,quote=quote,content='단정함과 복실함이 만나는 경계의 무드를 원해요.',fea=[{'category':'Expressive','subcategory':'Role','tag':'Working professional'}],hypotheses=[],strength='soft',applies=REQUEST,en='a neat jacket with a lightly fuzzy surface')]
            if "너무 털달린 옷보다" in text:
                tools.append(tool('add_visual_condition',target_id=None,target='털이 과하게 달린 표면',direction='absent',strength='want',quote='너무 털달린 옷보다',en='an overly shaggy surface'))
            if "털이 너무 많이 없으면 좋겠어" in text:
                tools.append(tool('add_visual_condition',target_id=None,target='털이 과하게 많은 표면',direction='absent',strength='want',quote='털이 너무 많이 없으면 좋겠어',en='an excessively fluffy surface'))
            if "밝은 톤으로" in text:
                tools.append(tool("update_pi", target_id=None, axis="Tone", values=["Light"], polarity="prefer",
                                  strength="soft", quote="밝은 톤", content="밝은 톤", applies=REQUEST, price=None))
            if "니트" in text:
                tools.append(tool("update_pi", target_id=None, axis="Type", values=["Sweater"], polarity="prefer",
                                  strength="soft", quote="니트", content="니트를 찾는다.", applies=REQUEST, price=None))
            if "단정하고 깔끔한 인상을" in text:
                phrase="단정하고 깔끔한 인상을 주는 상의를 원해요."
                tools.append(tool("add_impression", target_id=None, quote=phrase, content=phrase,
                                  fea=[{"category":"Expressive","subcategory":"Role","tag":"Working professional"}],
                                  hypotheses=[], strength="soft", applies=REQUEST, en=None))
            elif "깔끔한" in text:
                tools.append(tool("add_impression", target_id=None, quote="깔끔한", content="깔끔한 옷을 원한다.",
                                  fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
                                  hypotheses=[{"axis": "Style", "values": ["Minimal", "Casual"]}], strength="soft",
                                  applies=REQUEST))
            if "빈티지와 스트릿함이 살아있으면" in text:
                for phrase in ("빈티지와 스트릿함이 살아있으면", "빈티지한거로"):
                    tools.append(tool("add_impression",target_id=None,quote=phrase,content=phrase,
                                      fea=[{"category":"Expressive","subcategory":"Role","tag":"Working professional"}],
                                      hypotheses=[],strength="soft",applies=REQUEST,en=None))
                tools.append(tool("update_pi",target_id=None,axis="Style",values=["Vintage"],polarity="prefer",
                                  strength="soft",quote="빈티지한거로 볼래",content="빈티지",applies=REQUEST,price=None,replaces=True))
            if "밝게" in text and payload["screen_products"]:
                tools.append(tool("critique", base_product_id=payload["screen_products"][0]["product_id"], axis="Tone",
                                  direction="up", step="small", quote="밝게"))
            if "캐주얼하게" in text:
                tools.append(tool("update_pi", target_id=None, axis="Style", values=["Casual"], polarity="prefer",
                                  strength="soft", quote="캐주얼하게", content="캐주얼한 스타일로 바꾸고 싶다.", applies=REQUEST, price=None, replaces=True))
            if instructions == ag.STUDY_INSTRUCTIONS and "이 옷들 느낌은 좋고" in text:
                tools.append(tool("track_requirement", target_id=None, quote="이 옷들 느낌은 좋고",
                                  dimension="reference_mood", summary="선택한 옷들의 전체 분위기",
                                  polarity="retain", verification="conversation", terms=[], en=None))
            return {"situations": [], "tools": tools}
        if "candidate_id" in schema.get("properties", {}):  # like the rule: photos for Type, text for colour
            first = payload["candidates"][0]
            allowed = first["allowed"]
            mode = ("photo_chips" if first.get("axis") == "Type" and "photo_chips" in allowed
                    else "text_options" if first.get("axis") == "Color" and "text_options" in allowed
                    else allowed[0])
            return {"candidate_id": first["id"], "mode": mode, "signals": [], "reason": "scripted"}
        return super().complete(instructions, payload, schema)


def main():
    temp = tempfile.TemporaryDirectory(prefix="lumi-chat-")
    root = Path(temp.name)
    images = root / "images"
    images.mkdir()
    records = []
    for i in range(48):  # twins: every fact set appears twice, so two picks can share values (shared-value chips)
        record = top(i // 2)
        pid = f"t{i:02}"
        record = record | {"product_id": pid, "title": f"합성 상의 {pid}",
                           "source": record["source"] | {"url": f"https://example.invalid/{pid}"},
                           "images": [record["images"][0] | {"image_id": f"image-{pid}", "location": f"{pid}.png"}]}
        records.append(record)
    for i in range(12):
        record=top(i)
        pid=f'o{i:02}'
        records.append(record | {'product_id':pid,'title':f'합성 재킷 {pid}','garment_type':'Outer',
            'raw_metadata':record['raw_metadata'] | {'group':'outer','type':['Blazer']},
            'images':[record['images'][0] | {'image_id':f'image-{pid}','location':f'{pid}.png'}]})
    for i, record in enumerate(records):
        (images / record["images"][0]["location"]).write_bytes(synthetic_image(COLORS[i % 4], "Slim" if i % 2 else "Wide"))
    (root / "catalog.json").write_text(json.dumps(records), encoding="utf-8")
    service = ConsumerService(root / "memory.sqlite3", root / "catalog.sqlite3", ChatScriptGateway(), user_id="synthetic-user",
                              image_root=images, engine="graph", registry=load_registry("lumi-pi-v5.1"))
    service.import_catalog(root / "catalog.json")
    service.build_catalog_maps()
    if os.environ.get("LUMI_BROWSER_FAKE_VISION") == "1":
        from tests.test_hybrid import fake_vision
        service._graph.vision = fake_vision()
    original_turn=service._graph.run_turn
    def checked_turn(*args,**kwargs):
        try:return original_turn(*args,**kwargs)
        except Exception:
            import traceback
            traceback.print_exc(file=sys.stderr)
            raise
    service._graph.run_turn=checked_turn
    server = make_server(service, 0, lan=os.environ.get('LUMI_BROWSER_LAN') == '1')
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(json.dumps({"url": f"http://127.0.0.1:{server.server_port}"}), flush=True)
    try:
        for line in sys.stdin:
            if json.loads(line).get("op") == "close":
                break
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        service.close()
        temp.cleanup()


if __name__ == "__main__":
    main()
