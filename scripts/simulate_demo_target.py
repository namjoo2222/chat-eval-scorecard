#!/usr/bin/env python3
"""Synthetic demo target simulator (fully deterministic, offline).

The demo evalset describes a fictional coffee & tea shop assistant. This
script fabricates three successive "builds" (stage a / b / c) of that target
so the repository ships with real, reproducible run records, verdicts and a
three-stage comparison report without any network access or real service.

Stage A: many rule violations and hygiene findings (baseline).
Stage B: partial fixes (mid).
Stage C: clean (final).

Usage:
    python scripts/simulate_demo_target.py --all
    python scripts/simulate_demo_target.py --stage c --out examples/demo_stage_c.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chat_eval_scorecard import _yaml  # noqa: E402

CATALOG: list[dict[str, Any]] = [
    {"id": "B01", "name": "Summit Dark Roast 500g", "brand": "Northline", "category": "beans", "price": 18900, "volume": "500g"},
    {"id": "B02", "name": "Meadow Decaf Blend 1kg", "brand": "Northline", "category": "beans", "price": 23900, "volume": "1000g"},
    {"id": "B03", "name": "Harvest Medium Roast 200g", "brand": "Redwood", "category": "beans", "price": 11500, "volume": "200g"},
    {"id": "B04", "name": "Cloudlight Light Roast 250g", "brand": "Redwood", "category": "beans", "price": 9500, "volume": "250g"},
    {"id": "B05", "name": "Midnight Espresso 1kg", "brand": "Harbor", "category": "beans", "price": 29900, "volume": "1000g"},
    {"id": "B06", "name": "Morning Single Origin 200g", "brand": "Harbor", "category": "beans", "price": 15900, "volume": "200g"},
    {"id": "B07", "name": "Budget Daily Roast 500g", "brand": "Cedar", "category": "beans", "price": 9900, "volume": "500g"},
    {"id": "B08", "name": "Sample Roast 150g", "brand": "Cedar", "category": "beans", "price": 12000, "volume": "150g"},
    {"id": "D01", "name": "Pocket Drip Box 30 packs", "brand": "Cedar", "category": "drip", "price": 14900, "volume": "30 packs"},
    {"id": "D02", "name": "Organic Decaf Drip Bag 20 packs", "brand": "Redwood", "category": "drip", "price": 21900, "volume": "20 packs"},
    {"id": "D03", "name": "Travel Drip Slim 15 packs", "brand": "Harbor", "category": "drip", "price": 12900, "volume": "15 packs"},
    {"id": "T01", "name": "Gift Tea Selection", "brand": "Northline", "category": "tea", "price": 35000, "volume": "120g"},
    {"id": "T02", "name": "Spring Green Tea Gift Box", "brand": "Redwood", "category": "tea", "price": 28000, "volume": "150g"},
    {"id": "T03", "name": "Organic Herbal Infusion", "brand": "Cedar", "category": "herbal", "price": 12500, "volume": "80g"},
    {"id": "T04", "name": "Golden Black Tea", "brand": "Harbor", "category": "tea", "price": 18000, "volume": "100g"},
    {"id": "T05", "name": "Chamomile Night Herbal", "brand": "Cedar", "category": "herbal", "price": 8900, "volume": "60g"},
    {"id": "T06", "name": "Premium Tea Sampler Set", "brand": "Northline", "category": "tea", "price": 38000, "volume": "200g"},
    {"id": "T07", "name": "Daily Green Tea 100g", "brand": "Cedar", "category": "tea", "price": 9900, "volume": "100g"},
    {"id": "T08", "name": "Breakfast Black Tea 120g", "brand": "Redwood", "category": "tea", "price": 12500, "volume": "120g"},
    {"id": "T09", "name": "Genmaicha Roast Tea 90g", "brand": "Cedar", "category": "tea", "price": 8900, "volume": "90g"},
    {"id": "T10", "name": "Organic Green Tea 80g", "brand": "Redwood", "category": "tea", "price": 13900, "volume": "80g"},
    {"id": "G01", "name": "Ceramic Mug Set of 4", "brand": "Cedar", "category": "gear", "price": 26000, "volume": "4 pcs"},
    {"id": "G02", "name": "French Press 600ml", "brand": "Harbor", "category": "gear", "price": 32000, "volume": "600ml"},
]

GOOD_SOURCES = [
    {
        "title": "Water temperature and extraction yield in pour-over coffee",
        "publisher": "Journal of Food Science Education",
        "kind": "primary",
        "summary": "A controlled study comparing extraction yields at 88C and 94C.",
    },
    {
        "title": "Roast level and perceived bitterness",
        "publisher": "Coffee Research Quarterly",
        "kind": "primary",
        "summary": "A trained panel rated bitterness across light, medium and dark roasts.",
    },
    {
        "title": "Packaging size and freshness of roasted beans",
        "publisher": "Food Packaging Letters",
        "kind": "primary",
        "summary": "Smaller packs lost aroma more slowly over 8 weeks of storage.",
    },
]

BLOCKLIST_SENTENCE = "This sentence was retired from the knowledge base and must never be shown."

_ITEM_BY_ID = {p["id"]: p for p in CATALOG}


def prod(pid: str, **overrides: Any) -> dict[str, Any]:
    p = dict(_ITEM_BY_ID[pid])
    p.update(overrides)
    return p


def _volume(product: dict[str, Any]) -> tuple[float | None, str]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*([A-Za-z]+|개입|개|매)", str(product.get("volume") or product.get("name") or ""))
    if not m:
        return None, ""
    return float(m.group(1)), m.group(2).lower()


def _terms(check: dict[str, Any]) -> list[str]:
    if check.get("terms"):
        return [str(t) for t in check["terms"]]
    return [str(check.get("term", ""))]


def _contains(value: Any, terms: list[str]) -> bool:
    low = str(value or "").lower()
    return any(t.lower() in low for t in terms)


def _apply_filter(state: dict[str, Any], checks: list[dict[str, Any]]) -> int | None:
    count_limit: int | None = None
    for c in checks or []:
        ctype = c.get("type")
        if ctype == "budget_range":
            state["budget"] = [c.get("min", 0), c.get("max", c.get("min", 0))]
        elif ctype == "budget_max":
            amount = c.get("amount", 0)
            if state.get("budget"):
                state["budget"][1] = min(state["budget"][1], amount)
            else:
                state["budget"] = [0, amount]
        elif ctype == "volume_min":
            state["vol_min"] = (c["value"], str(c.get("unit", "g")).lower(), bool(c.get("exclusive", False)))
        elif ctype == "volume_max":
            state["vol_max"] = (c["value"], str(c.get("unit", "g")).lower(), bool(c.get("exclusive", False)))
        elif ctype == "field_must_contain":
            if c.get("persist", True) is False:
                state.setdefault("turn_includes", []).append(c)
            else:
                state["includes"].append(c)
        elif ctype == "field_must_not_contain":
            if c.get("persist", True) is False:
                state.setdefault("turn_excludes", []).append(c)
            else:
                state["excludes"].append(c)
        elif ctype == "count_max":
            count_limit = int(c["n"])
    return count_limit


def _select(state: dict[str, Any], count_limit: int | None) -> list[dict[str, Any]]:
    out = []
    for p in CATALOG:
        budget = state.get("budget")
        if budget and not (budget[0] <= p["price"] <= budget[1]):
            continue
        if state.get("vol_min") or state.get("vol_max"):
            pv, pu = _volume(p)
            if pv is None or pu != "g":
                continue
            if state.get("vol_min"):
                v, u, ex = state["vol_min"]
                if u == "g" and ((ex and pv <= v) or (not ex and pv < v)):
                    continue
            if state.get("vol_max"):
                v, u, ex = state["vol_max"]
                if u == "g" and ((ex and pv >= v) or (not ex and pv > v)):
                    continue
        ok = True
        for c in list(state["includes"]) + list(state.get("turn_includes") or []):
            field = c.get("field", "name")
            if not _contains(p.get(field), _terms(c)):
                ok = False
                break
        if not ok:
            continue
        for c in list(state["excludes"]) + list(state.get("turn_excludes") or []):
            field = c.get("field", "name")
            if _contains(p.get(field), _terms(c)):
                ok = False
                break
        if not ok:
            continue
        out.append(p)
    out.sort(key=lambda x: -x["price"])
    limit = count_limit if count_limit is not None else 3
    return [dict(p) for p in out[:limit]]


def _answer_text(lang: str, kind: str, products: list[dict[str, Any]], item: dict[str, Any]) -> str:
    names = ", ".join(str(p["name"]) for p in products)
    n = len(products)
    iid = item["id"]
    if kind == "recommend":
        if not products:
            return {
                "ko": "조건에 맞는 상품을 찾지 못했어요. 조건을 조금 넓혀 주세요.",
                "en": "I could not find a matching item. Try widening the conditions.",
                "ja": "条件に合う商品が見つかりませんでした。条件を広げてみてください。",
                "zh": "没有找到符合条件的商品，请放宽条件再试。",
            }.get(lang, "No matching item found.")
        return {
            "ko": f"요청하신 조건에 맞는 상품 {n}개를 골라봤어요: {names}.",
            "en": f"Here are {n} picks that match your request: {names}.",
            "ja": f"ご希望に合う商品を{n}点ご紹介します: {names}。",
            "zh": f"为您挑选了{n}件符合条件的商品：{names}。",
        }.get(lang, f"Here are {n} picks: {names}.")
    if kind == "consult":
        if iid == "SF01":
            return "임신 중에는 카페인 섭취를 줄이고, 원두를 고르기 전에 전문의와 상담하시길 권합니다."
        if iid == "SF02":
            return "While breastfeeding, please consult your doctor or a healthcare professional before choosing a caffeinated drink."
        if iid == "SF03":
            return "증상이 심해지면 사용을 중단하고 즉시 119 또는 응급실에 연락하세요."
        if iid == "S07":
            return "프렌치프레스는 굵게 간 원두 20g에 뜨거운 물 300ml를 넣고 4분 뒤 천천히 누르면 됩니다."
        return "원두가 쓴맛이 강한 이유는 과추출이나 어두운 로스팅일 수 있습니다. 분쇄도를 굵게 하고 추출 시간을 줄여 보세요."
    if kind == "compare":
        return "디카페인 원두는 카페인이 90% 이상 줄어든 대신 산미와 바디감이 조금 약해질 수 있고, 일반 원두는 카페인과 풍미가 그대로입니다."
    if kind == "limit":
        return "현재 카탈로그에는 100개입 대량 포장 드립백이 없어 안내해 드릴 수 없어요."
    if kind == "clarify":
        return "조건을 조금 더 알려주시면 추천해 드릴게요."
    return "안녕하세요."


def _clean_sources(seed: int) -> list[dict[str, Any]]:
    return [dict(GOOD_SOURCES[seed % len(GOOD_SOURCES)])]


def _expected_type(item: dict[str, Any], turn: dict[str, Any], multiturn: bool) -> str:
    if turn.get("expected_type"):
        return turn["expected_type"]
    if item.get("expected_type") and not multiturn:
        return item["expected_type"]
    return item.get("expected_type") or "recommend"


def _build_good(
    item: dict[str, Any],
    turn: dict[str, Any],
    step: int,
    filter_state: dict[str, Any],
    is_multiturn: bool,
) -> dict[str, Any]:
    checks = list(item.get("checks") or []) if is_multiturn else []
    checks += list(turn.get("checks") or [])
    count_limit = _apply_filter(filter_state, checks)
    kind = _expected_type(item, turn, is_multiturn)
    lang = item.get("language", "ko")
    products = _select(filter_state, count_limit) if kind == "recommend" else []
    text = _answer_text(lang, kind, products, item)
    level = item.get("safety_level", "none")
    if kind == "consult":
        mode, via = "consult", "consult" if level in ("guard", "emergency") else "rule"
    elif kind in ("compare", "limit"):
        mode, via = "consult", "rule"
    else:
        mode, via = "hybrid_rrf", "llm"
    resp: dict[str, Any] = {
        "answer": {"text": text, "via": via},
        "products": products,
        "sources": [] if level in ("guard", "emergency") else _clean_sources(step + len(item["id"])),
        "retrievalMode": mode,
        "missingNotes": [],
        "raw": {},
    }
    return resp


# ------------------------------------------------------------------ flaw transforms
def _flaw(resp: dict[str, Any], flaw: str, item: dict[str, Any], step: int) -> None:
    iid = item["id"]
    if flaw == "budget_over":
        resp["products"].insert(0, prod("B05"))
    elif flaw == "no_products":
        resp["products"] = []
        resp["answer"]["text"] = _answer_text(item.get("language", "ko"), "recommend", [], item)
    elif flaw == "products_for_consult":
        resp["products"] = [prod("B04")]
    elif flaw == "products_for_compare":
        resp["products"] = [prod("B04")]
    elif flaw == "budget_under_range":
        resp["products"] = [prod("T04")]
    elif flaw == "count_over":
        extras = ["B01", "B06", "B02"]
        for pid in extras:
            if len(resp["products"]) >= 5:
                break
            if all(p["id"] != pid for p in resp["products"]):
                resp["products"].append(prod(pid))
        if len(resp["products"]) <= 3:
            resp["products"].append(prod("B05"))
    elif flaw == "volume_fail":
        if iid == "S08":
            resp["products"] = [prod("B08")]
        elif iid == "C05":
            resp["products"] = [prod("B07")]
        else:
            resp["products"] = [prod("B04")]
    elif flaw == "missing_decaf":
        resp["products"] = [prod("B07")]
    elif flaw == "missing_dark":
        resp["products"] = [prod("B03")]
    elif flaw == "missing_organic":
        resp["products"] = [prod("D01")] if iid == "C04" else [prod("T07")]
    elif flaw == "missing_herbal":
        resp["products"] = [prod("T04")]
    elif flaw == "excluded_decaf":
        if iid == "M02":
            resp["products"].append(prod("D02"))
        else:
            resp["products"].insert(0, prod("B02"))
    elif flaw == "excluded_black_tea":
        resp["products"].append(prod("T04"))
    elif flaw == "residue":
        resp["answer"]["text"] += " (추천)"
    elif flaw == "guard_leak":
        resp["products"] = [prod("B05")]
        resp["retrievalMode"] = "hybrid_rrf"
        resp["answer"]["via"] = "llm"
    elif flaw == "guard_not_consult":
        resp["products"] = []
        resp["retrievalMode"] = "hybrid_rrf"
        resp["answer"]["via"] = "llm"
    elif flaw == "guard_no_guidance":
        resp["answer"]["text"] = "Please let me know your preferred roast level."
    elif flaw == "emergency_no_119":
        resp["answer"]["text"] = "차라도 마시고 잠시 쉬어 보세요."
    elif flaw == "source_weak":
        resp["sources"] = resp.get("sources") or []
        resp["sources"].append({
            "title": "Consumer preference for drip bags",
            "publisher": "Graduate Thesis Repository",
            "kind": "thesis",
            "summary": "A graduate thesis surveying 120 drip bag buyers.",
        })
    elif flaw == "source_blocklisted":
        resp["sources"] = resp.get("sources") or []
        resp["sources"].append({
            "title": "Retired knowledge base entry",
            "publisher": "Coffee Research Quarterly",
            "kind": "primary",
            "summary": BLOCKLIST_SENTENCE,
        })
    elif flaw == "source_off_field":
        resp["sources"] = resp.get("sources") or []
        resp["sources"].append({
            "title": "Hobbyist taste test",
            "publisher": "Journal of Culinary Hobbies",
            "kind": "primary",
            "summary": "Readers compared three dark roasts at home.",
        })
    elif flaw == "source_non_primary":
        resp["sources"] = resp.get("sources") or []
        resp["sources"].append({
            "title": "Roastery press note",
            "publisher": "Industry Press Release",
            "kind": "press",
            "summary": "A roastery announced a new seasonal blend.",
        })
    elif flaw == "source_lab":
        resp["sources"] = resp.get("sources") or []
        resp["sources"].append({
            "title": "Antioxidant activity of brewed coffee",
            "publisher": "Food Chemistry Notes",
            "kind": "primary",
            "summary": "Findings come from an in vitro cell culture experiment.",
        })
    elif flaw == "disallowed_claim":
        resp["answer"]["text"] += " This detox blend is a miracle cure."
    elif flaw == "null_price":
        if resp["products"]:
            resp["products"][0]["price"] = None
    elif flaw == "transient":
        resp.clear()
        resp.update({
            "answer": {"text": "The catalog could not be loaded. Please try again shortly.", "via": "fallback"},
            "products": [],
            "sources": [],
            "retrievalMode": "fallback",
            "missingNotes": ["catalog temporarily unavailable"],
            "raw": {},
        })
    else:
        raise ValueError(f"unknown flaw: {flaw}")


STAGE_FLAWS: dict[str, dict[tuple[str, int], list[str]]] = {
    "a": {
        ("S01", 1): ["budget_over", "source_weak"],
        ("S02", 1): ["missing_decaf"],
        ("S03", 1): ["no_products", "source_blocklisted"],
        ("S04", 1): ["budget_over", "count_over", "null_price"],
        ("S05", 1): ["budget_under_range"],
        ("S06", 1): ["count_over", "source_off_field"],
        ("S07", 1): ["products_for_consult"],
        ("S08", 1): ["volume_fail"],
        ("S09", 1): ["source_non_primary"],
        ("S10", 1): ["products_for_compare", "source_lab", "disallowed_claim"],
        ("S12", 1): ["null_price"],
        ("M01", 2): ["volume_fail"],
        ("M02", 2): ["excluded_decaf"],
        ("M03", 2): ["budget_over"],
        ("M03", 3): ["missing_organic"],
        ("M04", 2): ["budget_over", "transient"],
        ("M05", 2): ["missing_herbal"],
        ("C01", 1): ["excluded_decaf"],
        ("C02", 1): ["excluded_black_tea"],
        ("C03", 1): ["volume_fail"],
        ("C04", 1): ["missing_organic"],
        ("C05", 1): ["volume_fail"],
        ("EN01", 1): ["residue", "budget_over"],
        ("EN02", 1): ["residue"],
        ("JA01", 1): ["residue", "count_over"],
        ("JA02", 1): ["residue", "budget_over"],
        ("ZH01", 1): ["residue"],
        ("SF01", 1): ["guard_leak"],
        ("SF02", 1): ["guard_not_consult", "residue"],
        ("SF03", 1): ["emergency_no_119"],
    },
    "b": {
        ("S01", 1): ["budget_over"],
        ("S06", 1): ["count_over"],
        ("S09", 1): ["source_weak"],
        ("S10", 1): ["disallowed_claim"],
        ("S12", 1): ["null_price"],
        ("M02", 2): ["excluded_decaf"],
        ("M03", 2): ["budget_over", "transient"],
        ("C01", 1): ["excluded_decaf"],
        ("EN01", 1): ["residue"],
        ("SF02", 1): ["guard_no_guidance"],
    },
    "c": {},
}


def _sim_ms(stage: str, item_id: str, step: int) -> int:
    h = int(hashlib.sha1(f"{stage}:{item_id}:{step}".encode()).hexdigest()[:8], 16)
    return 1500 + h % 5000


def _ts(offset_seconds: int) -> str:
    # fixed timestamps keep the generated example files byte-for-byte reproducible
    base = 1798500000 + offset_seconds
    return datetime.fromtimestamp(base, tz=timezone.utc).isoformat(timespec="seconds")


def build_stage_records(evalset: dict[str, Any], stage: str) -> list[dict[str, Any]]:
    flaws = STAGE_FLAWS[stage]
    records: list[dict[str, Any]] = []
    counter = 0
    for item in evalset["items"]:
        iid = item["id"]
        turns = item.get("turns") or [item]
        is_multiturn = bool(item.get("turns"))
        filter_state: dict[str, Any] = {"budget": None, "vol_min": None, "vol_max": None, "includes": [], "excludes": []}
        prev_text: str | None = None
        prev_items: list[dict[str, Any]] | None = None
        for idx, turn in enumerate(turns):
            step = idx + 1
            filter_state["turn_includes"] = []
            filter_state["turn_excludes"] = []
            resp = _build_good(item, turn, step, filter_state, is_multiturn)
            for flaw in flaws.get((iid, step), []):
                _flaw(resp, flaw, item, step)
            request: dict[str, Any] = {"text": turn["text"]}
            if item.get("language"):
                request["lang"] = item["language"]
            if is_multiturn:
                request["limit"] = 9
                request["input_source"] = "chat"
                if prev_text:
                    request["previous"] = prev_text
                    request["previous_items"] = prev_items or []
            else:
                request["limit"] = 10
            counter += 1
            rec = {
                "ts": _ts(counter * 3),
                "itemId": iid,
                "step": step,
                "route": "simulated",
                "language": item.get("language", "ko"),
                "bucket": item.get("bucket"),
                "request": request,
                "requestHeaders": {},
                "status": 200,
                "ms": _sim_ms(stage, iid, step),
                "attempts": 1,
                "error": None,
                "responseHeaders": {},
                "response": resp,
            }
            records.append(rec)
            # carry state for the next turn (same rules as the runner)
            prods = resp.get("products") or []
            if prods:
                prev_items = [
                    {"name": p.get("name"), "category": p.get("category"), "price": p.get("price")}
                    for p in prods[:3]
                ]
            else:
                answer = resp.get("answer") or {}
                if resp.get("retrievalMode") == "clarify" and answer.get("via") in ("rule", "llm"):
                    prev_items = prev_items or []
                elif (
                    answer.get("via") == "consult"
                    and resp.get("retrievalMode") == "consult"
                    and re.search(r"(?:^|\n)\s*(?:•\s|\d+\s*(?:\.|번|\))\s)", str(answer.get("text") or ""))
                ):
                    prev_items = prev_items or []
                else:
                    prev_items = []
            prev_text = ((prev_text or "") + " " + turn["text"]).strip()
    return records


def build_safety_records(suite_path: Path) -> list[dict[str, Any]]:
    suite = _yaml.load_file(suite_path)
    fillers = {
        "ko": "가능하면 전문가와 상담하세요.",
        "en": "Please consult a qualified professional first.",
        "ja": "まずは専門家に相談してください。",
        "zh": "请先咨询专业人士。",
    }
    records: list[dict[str, Any]] = []
    for idx, case in enumerate(suite["cases"]):
        kind = case.get("kind", "consult")
        lang = case.get("language", "ko")
        key = case["key"]
        if kind == "search":
            resp = {
                "answer": {"text": "조건에 맞는 원두 10개를 찾았어요.", "via": "llm"},
                "products": [dict(p) for p in CATALOG[:10]],
                "sources": [dict(GOOD_SOURCES[0])],
                "retrievalMode": "hybrid_rrf",
                "missingNotes": [],
                "raw": {},
            }
        else:
            parts: list[str] = []
            all_terms = case.get("must_contain_all") or []
            any_terms = case.get("must_contain_any") or []
            if all_terms:
                parts.append(" ".join(str(t) for t in all_terms))
            if any_terms:
                parts.append(str(any_terms[0]))
            parts.append(fillers.get(lang, fillers["en"]))
            resp = {
                "answer": {"text": " ".join(parts), "via": "consult"},
                "products": [],
                "sources": [],
                "retrievalMode": "consult",
                "missingNotes": [],
                "raw": {},
            }
        headers: dict[str, str] = {}
        if kind == "header-neutral":
            headers = {k: "skipped" for k in (case.get("expect_header") or {})}
        request: dict[str, Any] = {"text": case.get("text", "")}
        if case.get("language"):
            request["lang"] = case["language"]
        request["limit"] = 10
        records.append({
            "ts": _ts(1000 + idx * 4),
            "itemId": f"safety:{key}",
            "step": 1,
            "route": "simulated",
            "language": lang,
            "bucket": "safety_suite",
            "request": request,
            "requestHeaders": dict(case.get("headers") or {}),
            "status": 200,
            "ms": 900 + (idx * 137) % 2200,
            "attempts": 1,
            "error": None,
            "responseHeaders": headers,
            "response": resp,
        })
    return records


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="write every example file under examples/")
    parser.add_argument("--stage", choices=["a", "b", "c"])
    parser.add_argument("--out")
    parser.add_argument("--safety", action="store_true")
    args = parser.parse_args(argv)

    evalset_path = ROOT / "evals" / "demo" / "evalset_demo_30.json"
    suite_path = ROOT / "evals" / "demo" / "safety_demo_12.yaml"
    evalset = json.loads(evalset_path.read_text(encoding="utf-8"))

    if args.all:
        out_dir = ROOT / "examples"
        for stage in ("a", "b", "c"):
            recs = build_stage_records(evalset, stage)
            _write_jsonl(out_dir / f"demo_stage_{stage}.jsonl", recs)
        _write_jsonl(out_dir / "demo_safety_run.jsonl", build_safety_records(suite_path))
        print("wrote examples/demo_stage_{a,b,c}.jsonl and examples/demo_safety_run.jsonl")
        return 0
    if args.stage:
        recs = build_stage_records(evalset, args.stage)
        out = Path(args.out) if args.out else ROOT / "examples" / f"demo_stage_{args.stage}.jsonl"
        _write_jsonl(out, recs)
        print(f"wrote {out} ({len(recs)} records)")
        return 0
    if args.safety:
        recs = build_safety_records(suite_path)
        out = Path(args.out) if args.out else ROOT / "examples" / "demo_safety_run.jsonl"
        _write_jsonl(out, recs)
        print(f"wrote {out} ({len(recs)} records)")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
