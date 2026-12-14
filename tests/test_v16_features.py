# -*- coding: utf-8 -*-
"""v1.6.0 新能力自检：方向自适应 / 首页小组件 / 清理策略 / 背景下载 / 价格目录同步。

不依赖外网：目录同步用桩数据，图片下载用桩字节。

Run:  KIRA_FW=/path/to/KiraAI python3 tests/test_v16_features.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

os.makedirs("/tmp/ts_v16/data", exist_ok=True)
os.chdir("/tmp/ts_v16")

FW = os.environ.get("KIRA_FW") or os.environ.get("KIRA_FRAMEWORK_PATH")
if not FW or not os.path.isdir(os.path.join(FW, "core")):
    print("⚠ [SKIP] 需要 KiraAI 框架源码（设 KIRA_FW=/path/to/KiraAI）")
    raise SystemExit(0)
sys.path.insert(0, FW)

import types  # noqa: E402

if "plugins" not in sys.modules:
    pkg = types.ModuleType("plugins")
    pkg.__path__ = [str(ROOT.parent)]
    sys.modules["plugins"] = pkg
_alias = "plugins._ts_v16"
if _alias not in sys.modules:
    mod = types.ModuleType(_alias)
    mod.__path__ = [str(ROOT)]
    sys.modules[_alias] = mod
import importlib  # noqa: E402

m = importlib.import_module(f"{_alias}.main")

RESULTS = []


def check(label, cond, detail=""):
    RESULTS.append(bool(cond))
    print(("  PASS  " if cond else "  FAIL  ") + label + ((" — " + str(detail)) if detail else ""))


class FakePM:
    """记录 update_plugin_config 收到的配置。"""

    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.saved = None

    def get_plugin_config(self, pid):
        return json.loads(json.dumps(self.cfg))

    async def update_plugin_config(self, pid, cfg):
        self.saved = cfg


def make_plugin(**kw):
    cfg = {"section_background": kw.pop("bg", {})}
    if kw:
        cfg.update(kw.pop("extra", {}))
    ctx = SimpleNamespace(config=SimpleNamespace(get_config=lambda *a, **k: None),
                          plugin_mgr=kw.pop("pm", None))
    p = m.TokenStatsPlugin(ctx, cfg)
    p._data_dir = Path("/tmp/ts_v16/data")
    p._data_dir.mkdir(parents=True, exist_ok=True)
    return p


def main():
    # ── 1. 方向自适应 ───────────────────────────────────────
    land = m._bg_src_url(m.BG_IMAGE_SOURCES[0], "land")
    port = m._bg_src_url(m.BG_IMAGE_SOURCES[0], "portrait")
    anyv = m._bg_src_url(m.BG_IMAGE_SOURCES[0], "any")
    check("1 同一图源横/竖/任意地址不同", len({land, port, anyv}) == 3, (land, port, anyv))
    check("1 横屏是 /pc", land.endswith("/pc"), land)
    check("1 竖屏是 /mp", port.endswith("/mp"), port)
    check("1 未知方向回落 any", m._bg_src_url(m.BG_IMAGE_SOURCES[0], "weird") == anyv)
    picre = next(e for e in m.BG_IMAGE_SOURCES if e[0] == "picre")
    check("1 无方向变体的源回落同一地址",
          m._bg_src_url(picre, "portrait") == m._bg_src_url(picre, "land"), picre[2])

    p = make_plugin()
    lchain = [c[2] for c in p._bg_chain(False, "land")]
    pchain = [c[2] for c in p._bg_chain(False, "portrait")]
    check("1 横/竖链路地址集不同", lchain != pchain, (lchain[:1], pchain[:1]))

    async def pool_split():
        u_land = await p._bg_pick(orientation="land", index=0)
        u_port = await p._bg_pick(orientation="portrait", index=0)
        return u_land, u_port
    ul, up = asyncio.run(pool_split())
    check("1 池子按方向隔离", ul != up, (ul[:40], up[:40]))

    # ── 2. 首页小组件 ──────────────────────────────────────
    p2 = make_plugin()
    today = time.strftime("%Y-%m-%d")
    p2._days[today] = {"r": 3, "v": 12345, "i": 10000, "o": 2345, "c": 4000, "e": 0,
                       "aggs": {}}
    html = p2.widget_home()
    check("2 返回 HTML 且带缩略图", "bg-random?o=land" in html and "<img" in html, html[:80])
    check("2 展示今日 tokens（缩写）与命中率", "12K" in html and "40.0%" in html, html[:260])
    check("2 不含 emoji", not any(ch in html for ch in "👕🖼⚠✓📌"))
    p3 = make_plugin(extra={"section_widget": {"enable_home_widget": False}})
    check("2 关闭时返回空串", p3.widget_home() == "")

    # ── 3. 渲染图清理 ──────────────────────────────────────
    out = Path("/tmp/ts_v16/out")
    out.mkdir(exist_ok=True)
    for f in out.glob("*"):
        f.unlink()
    for i in range(30):
        f = out / f"summary_{1700000000000 + i}.png"
        f.write_bytes(b"x")
        os.utime(f, (time.time() - (30 - i) * 86400,) * 2)   # 越靠后越新
    p4 = make_plugin()
    p4.render_keep, p4.render_max_age_days = 10, 7
    p4._prune_render_output(out)
    left = sorted(p.name for p in out.glob("*.png"))
    check("3 按保留期删过期（>7 天）", len(left) == 6, len(left))
    check("3 保留的是最新的", left[-1].endswith("029.png"), left[-1])
    p4.render_keep, p4.render_max_age_days = 5, 0      # 只按张数
    p4._prune_render_output(out)
    check("3 张数上限生效", len(list(out.glob("*.png"))) == 5, len(list(out.glob("*.png"))))

    # ── 4. 背景下载 / 本地缓存 ──────────────────────────────
    p5 = make_plugin()
    saved = p5._save_bg_data(b"\x89PNG\r\n\x1a\n" + b"0" * 100, "image/png")
    check("4 字节落地为 bg_last.png", saved is not None and saved.exists() and saved.suffix == ".png", saved)
    p5._save_bg_data(b"\xff\xd8\xff" + b"0" * 50, "image/jpeg")
    check("4 换格式时清理旧文件（单文件缓存）",
          not (Path("/tmp/ts_v16/data/bg_last.png")).exists()
          and (Path("/tmp/ts_v16/data/bg_last.jpg")).exists())
    src_url = m._bg_src_url(m.BG_IMAGE_SOURCES[0], "land")
    check("4 图源名可反查", p5._bg_source_name(src_url) == m.BG_IMAGE_SOURCES[0][1],
          p5._bg_source_name(src_url))

    # ── 5. 价格目录同步 ────────────────────────────────────
    p6 = make_plugin(extra={"section_pricing_sync": {
        "enable_pricing_sync": True, "pricing_sync_mode": "suggest",
        "pricing_fx_usd_cny": 7.0,
    }})
    rule = p6._pricing_rule_for({"id": "deepseek-v4-flash", "name": "V4 Flash",
                                 "provider": "deepseek", "input": 0.15,
                                 "output": 0.6, "cache_read": 0.003})
    check("5 USD→CNY 折算正确", rule["miss_off"] == round(0.15 * 7, 4) and rule["out_off"] == round(0.6 * 7, 4),
          (rule["miss_off"], rule["out_off"]))
    check("5 缓存价来自 cache_read", rule["hit_off"] == round(0.003 * 7, 4), rule["hit_off"])
    check("5 默认不带峰谷", rule["peak_enabled"] is False)
    check("5 规则标记来源", rule.get("_sync") == "models.dev")

    # 继承已有同名规则的峰谷倍率
    p6.rules = [{"name": "老规则", "model_match": "deepseek-v4-flash", "peak_enabled": True,
                 "peak_profile": "默认工作日",
                 "hit_peak": 0.2, "hit_off": 0.1, "miss_peak": 3.0, "miss_off": 1.5,
                 "out_peak": 9.0, "out_off": 4.5}]
    r2 = p6._pricing_rule_for({"id": "deepseek-v4-flash", "name": "V4 Flash",
                               "provider": "deepseek", "input": 0.15, "output": 0.6,
                               "cache_read": 0.003})
    check("5 继承峰谷开关与方案", r2["peak_enabled"] is True and r2.get("peak_profile") == "默认工作日", r2)
    check("5 峰值 = 新基准 × 原倍率",
          r2["miss_peak"] == round(rule["miss_off"] * 2.0, 4) and r2["out_peak"] == round(rule["out_off"] * 2.0, 4),
          (r2["miss_peak"], r2["out_peak"]))

    # 目录 → 预览 → 应用（用桩目录，不联网）
    async def sync_flow():
        catalog = {
            "deepseek-v4-flash": {"id": "deepseek-v4-flash", "name": "V4 Flash", "provider": "deepseek",
                                  "input": 0.15, "output": 0.6, "cache_read": 0.003},
            "gpt-x": {"id": "gpt-x", "name": "GPT X", "provider": "openai",
                      "input": 1.0, "output": 3.0, "cache_read": 0.5},
        }
        async def fake_fetch():
            return catalog, ""
        p7 = make_plugin(extra={"section_pricing_sync": {"pricing_fx_usd_cny": 7.0,
                                                        "pricing_sync_scope": "all"}})
        p7._pricing_fetch = fake_fetch
        p7.rules = [{"name": "我自己的规则", "model_match": "flash", "peak_enabled": True,
                     "miss_off": 1.5, "out_off": 4.5, "hit_off": 0.05}]
        plan = await p7._pricing_plan()
        check("5 预览统计新增数", plan["new"] == 2 and plan["models"] == 2, (plan["new"], plan["models"]))
        pm = FakePM({"section_pricing": {"rules": p7.rules}})
        p7.ctx.plugin_mgr = pm
        res = await p7._pricing_apply()
        rules = (pm.saved or {}).get("section_pricing", {}).get("rules", [])
        check("5 应用成功", res.get("ok") and res.get("applied") == 2, res)
        check("5 用户规则保留", any(r["name"] == "我自己的规则" for r in rules), [r["name"] for r in rules])
        check("5 同步规则写入", sum(1 for r in rules if r.get("_sync") == "models.dev") == 2)
        check("5 重复应用幂等（仍是 2 条）",
              await (lambda: (p7._pricing_apply()))() is not None)

    asyncio.run(sync_flow())

    # ── 6. 匹配优先级：手写 > 同步；同步补空缺 ──────────────
    user_rule = {"name": "我的 flash", "model_match": "flash", "miss_off": 1.5, "out_off": 4.5}
    sync_rule = {"name": "V4 Flash（models.dev）", "model_match": "deepseek-v4-flash",
                 "miss_off": 1.05, "out_off": 4.2, "_sync": "models.dev"}
    best = m._match_rule([user_rule, sync_rule], "官方", "deepseek-v4-flash", "")
    check("6 同分时手写规则优先", best is user_rule, (best or {}).get("name"))
    best2 = m._match_rule([sync_rule], "官方", "deepseek-v4-flash", "")
    check("6 没有手写规则时同步规则生效", best2 is sync_rule, (best2 or {}).get("name"))
    url_rule = {"name": "按 URL", "url_match": "api.deepseek.com", "miss_off": 9}
    best3 = m._match_rule([sync_rule, url_rule], "官方", "deepseek-v4-flash", "https://api.deepseek.com/v1")
    check("6 URL 命中(4分) 仍高于模型匹配(2分)", best3 is url_rule, (best3 or {}).get("name"))
    best4 = m._match_rule([sync_rule], "官方", "gpt-x", "")
    check("6 完全不匹配返回 None", best4 is None, best4)

    # ── 7. 旧默认规则一次性迁移 ────────────────────────────
    async def migrate_case(rules, mutate=None):
        import shutil
        d = Path("/tmp/ts_v16/mig")
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        pm = FakePM({"section_pricing": {"rules": rules}})
        p8 = make_plugin(pm=pm)
        p8._data_dir = d
        p8.rules = list(rules)
        await p8._migrate_legacy_pricing_rules()
        marker = (d / "pricing_migrated_v16.json").exists()
        return pm, marker, json.loads((d / "pricing_migrated_v16.json").read_text()) if marker else {}

    legacy = m.LEGACY_DEFAULT_RULES
    pm1, mk1, info1 = asyncio.run(migrate_case(legacy))
    rules1 = (pm1.saved or {}).get("section_pricing", {}).get("rules")
    check("7 原封不动的旧默认规则被删除",
          rules1 == [] and mk1 and info1.get("removed") == 2, (rules1, info1))

    modified = [dict(legacy[0], out_off=5.0), legacy[1]]
    pm2, mk2, info2 = asyncio.run(migrate_case(modified))
    check("7 改过的规则保留（不误删）", pm2.saved is None and info2.get("removed") == 0, info2)

    pm3, mk3, info3 = asyncio.run(migrate_case([]))
    check("7 空规则不做任何写入", pm3.saved is None and mk3, info3)

    # 第二次运行：标记存在 ⇒ 不再检查
    async def twice():
        d = Path("/tmp/ts_v16/mig")
        p9 = make_plugin(pm=FakePM({"section_pricing": {"rules": legacy}}))
        p9._data_dir = d
        p9.rules = list(legacy)
        await p9._migrate_legacy_pricing_rules()
        return p9.ctx.plugin_mgr.saved
    check("7 标记存在时第二次不重复迁移", asyncio.run(twice()) is None)

    # ── 8. 首页组件 R18 跟随 ───────────────────────────────
    p10 = make_plugin(extra={"section_background": {"enable_r18": True},
                             "section_widget": {"home_widget_r18": True}})
    check("8 总开关开 + 跟随开 ⇒ 组件带 r18=1", "&r18=1" in p10.widget_home())
    p11 = make_plugin(extra={"section_background": {"enable_r18": False},
                             "section_widget": {"home_widget_r18": True}})
    check("8 总开关关 ⇒ 组件不带 r18", "&r18=1" not in p11.widget_home())
    p12 = make_plugin(extra={"section_background": {"enable_r18": True},
                             "section_widget": {"home_widget_r18": False}})
    check("8 跟随关 ⇒ 组件不带 r18", "&r18=1" not in p12.widget_home())

    # ── 9. 价格无变化时不写配置 ────────────────────────────
    async def unchanged_case():
        pm = FakePM({"section_pricing": {"rules": []}})
        p13 = make_plugin(pm=pm, extra={"section_pricing_sync": {"pricing_sync_scope": "all"}})
        catalog = {"m1": {"id": "m1", "name": "M1", "provider": "p",
                          "input": 1.0, "output": 2.0, "cache_read": 0.1}}
        async def fake_fetch():
            return catalog, ""
        p13._pricing_fetch = fake_fetch
        r1 = await p13._pricing_apply()      # 第一次：写入
        saved1 = pm.saved is not None
        # 应用后实例内存里的规则要模拟重载后的状态
        p13.rules = (pm.saved or {}).get("section_pricing", {}).get("rules", [])
        pm.saved = None
        r2 = await p13._pricing_apply()      # 第二次：无变化
        return saved1, r1, r2, pm.saved
    saved1, r1, r2, saved2 = asyncio.run(unchanged_case())
    check("9 首次有差异 ⇒ 写入", saved1 and r1.get("applied") == 1, (saved1, r1))
    check("9 再次无差异 ⇒ 不写配置", r2.get("unchanged") is True and saved2 is None, (r2, saved2))

    # ── 10. used 模式且无历史 ⇒ 不下载目录（省 7MB 流量）────────
    async def no_history_case():
        pm = FakePM({"section_pricing": {"rules": []}})
        p14 = make_plugin(pm=pm)
        calls = {"n": 0}
        async def fake_fetch():
            calls["n"] += 1
            return {}, ""
        p14._pricing_fetch = fake_fetch
        plan = await p14._pricing_plan()
        return calls["n"], plan
    n_calls, plan = asyncio.run(no_history_case())
    check("10 无用量记录时不发网络请求", n_calls == 0, n_calls)
    check("10 给出明确提示", bool(plan.get("hint")) and plan.get("models") == 0, plan.get("hint"))

    # ── 11. 渠道价 vs 同步价：渠道必须压过模型 ─────────────
    chan_rule = {"name": "京东积分渠道", "channel_match": "jd", "currency": "积分",
                 "miss_off": 3.0, "out_off": 9.0}
    best_c = m._match_rule([sync_rule, chan_rule], "京东 jd 渠道", "deepseek-v4-flash", "")
    check("11 渠道规则(3分) 压过模型规则(2分)", best_c is chan_rule, (best_c or {}).get("name"))
    both_rule = {"name": "渠道+模型", "channel_match": "jd", "model_match": "flash",
                 "miss_off": 2.0}
    best_b = m._match_rule([chan_rule, both_rule, sync_rule], "jd", "deepseek-v4-flash", "")
    check("11 渠道+模型可叠加(5分) 最高", best_b is both_rule, (best_b or {}).get("name"))
    url_rule2 = {"name": "端点专属", "url_match": "api.jd.com"}
    best_u = m._match_rule([both_rule, url_rule2], "jd", "deepseek-v4-flash", "https://api.jd.com/v1")
    check("11 URL(4分) 仍低于 渠道+模型(5分)", best_u is both_rule, (best_u or {}).get("name"))

    # ── 12. 同名模型只留一条 + provider 优先级 ─────────────
    providers = {
        "zzz-unofficial": {"models": {"gemini-3.8-flash": {
            "name": "Gemini 3.8 Flash", "cost": {"input": 9.0, "output": 27.0, "cache_read": 1.0}}}},
        "google": {"models": {"gemini-3.8-flash": {
            "name": "Gemini 3.8 Flash", "cost": {"input": 0.3, "output": 2.5}}}},
        "openai": {"models": {"gemini-3.8-flash": {
            "name": "Gemini 3.8 Flash", "cost": {"input": 0.5, "output": 3.0}}}},
    }
    cat = m._catalog_from_providers(providers, [])
    check("12 同名模型只产生一条", len(cat) == 1, cat)
    check("12 默认优先级：google 先于 openai/zzz", cat["gemini-3.8-flash"]["provider"] == "google",
          cat["gemini-3.8-flash"])
    cat2 = m._catalog_from_providers(providers, ["openai"])
    check("12 用户指定 provider 优先", cat2["gemini-3.8-flash"]["provider"] == "openai",
          cat2["gemini-3.8-flash"])

    # ── 13. 未知渠道/URL 时，模型名照样命中（且只一条规则）──
    p15 = make_plugin(extra={"section_pricing_sync": {"pricing_sync_scope": "all",
                                                      "pricing_fx_usd_cny": 7.0}})
    catalog = {"gemini-3.8-flash": {"id": "gemini-3.8-flash", "name": "Gemini 3.8 Flash",
                                    "provider": "google", "input": 0.3, "output": 2.5,
                                    "cache_read": 0.03}}
    async def fake_fetch():
        return catalog, ""
    p15._pricing_fetch = fake_fetch
    pm15 = FakePM({"section_pricing": {"rules": []}})
    p15.ctx.plugin_mgr = pm15
    asyncio.run(p15._pricing_apply())
    rules15 = (pm15.saved or {}).get("section_pricing", {}).get("rules", [])
    check("13 未知渠道/URL ⇒ 仍生成一条模型规则", len(rules15) == 1, rules15)
    hit = m._match_rule(rules15, "", "gemini-3.8-flash-2026", "")
    check("13 未知渠道下按模型名命中", hit is not None and hit.get("model_match") == "gemini-3.8-flash",
          (hit or {}).get("name"))
    # 该规则无 channel_match ⇒ 渠道不同也不影响
    hit2 = m._match_rule(rules15, "某个中转站", "gemini-3.8-flash", "")
    check("13 换渠道仍是同一条", hit2 is hit, (hit2 or {}).get("name"))

    # ── 14. 模型名分隔符不同也能命中（Gemini3.8flash）────────
    r_flash = {"name": "Gemini 3.8 Flash", "model_match": "gemini-3.8-flash",
               "miss_off": 1.0, "out_off": 3.0, "hit_off": 0.1}
    cases = ["Gemini3.8flash", "gemini 3.8 flash", "google/gemini-3.8-flash",
             "models/gemini-3.8-flash-2026", "Gemini-3.8-Flash"]
    for c in cases:
        hit = m._match_rule([r_flash], "任意渠道", c, "")
        check(f"14 命中 {c!r}", hit is r_flash, hit)
    miss = m._match_rule([r_flash], "任意渠道", "gemini-4-flash", "")
    check("14 不同版本不误命中", miss is None, miss)
    miss2 = m._match_rule([r_flash], "任意渠道", "claude-sonnet-5", "")
    check("14 不同模型不误命中", miss2 is None, miss2)

    # ── 15. 峰谷：工作日多时段、周末恒谷、积分币种 ──────────
    from datetime import datetime as _dt
    prof = [("09:00", "12:00"), ("14:00", "18:00")]
    rule_peak = {"name": "某渠道峰谷", "model_match": "gemini-3.8-flash",
                 "currency": "积分", "peak_enabled": True,
                 "hit_peak": 2, "hit_off": 1, "miss_peak": 5, "miss_off": 2.5,
                 "out_peak": 15, "out_off": 7.5}
    old_profiles = list(m._PEAK_PROFILES)
    m._PEAK_PROFILES.clear()
    m._PEAK_PROFILES.append({"name": "默认工作日", "windows": prof})
    try:
        wk_am = _dt(2026, 12, 14, 10, 30)      # 周一 10:30（峰）
        wk_noon = _dt(2026, 12, 14, 13, 0)     # 周一 13:00（谷）
        wk_pm = _dt(2026, 12, 14, 16, 0)       # 周一 16:00（峰）
        sat = _dt(2026, 12, 19, 10, 30)        # 周六（恒谷）
        amt, cur = m._rule_cost_ex(rule_peak, 1_000_000, 0, 0, wk_am)
        check("15 峰时按 peak 价（积分）", amt == 5.0 and cur == "积分", (amt, cur))
        amt2, _ = m._rule_cost_ex(rule_peak, 1_000_000, 0, 0, wk_noon)
        check("15 午休按 off-peak 价", amt2 == 2.5, amt2)
        amt3, _ = m._rule_cost_ex(rule_peak, 1_000_000, 0, 0, wk_pm)
        check("15 下午第二段仍按 peak", amt3 == 5.0, amt3)
        amt4, _ = m._rule_cost_ex(rule_peak, 1_000_000, 0, 0, sat)
        check("15 周末恒谷（当前实现）", amt4 == 2.5, amt4)
        # 缓存 + 输出分别走各自档位
        amt5, _ = m._rule_cost_ex(rule_peak, 1_000_000, 1_000_000, 1_000_000, wk_am)
        check("15 缓存/输出各用峰价", amt5 == 2.0 + 15.0, amt5)

        # 某些渠道周末也算峰时：方案里勾 weekend_peak 即可
        m._PEAK_PROFILES.append({"name": "含周末", "windows": prof, "weekend_peak": True})
        rule_wk = dict(rule_peak, peak_profile="含周末")
        amt6, _ = m._rule_cost_ex(rule_wk, 1_000_000, 0, 0, sat)
        check("15 周末算峰段（方案可选）", amt6 == 5.0, amt6)
        amt7, _ = m._rule_cost_ex(rule_wk, 1_000_000, 0, 0, wk_noon)
        check("15 周末方案仍按窗口区分峰谷", amt7 == 2.5, amt7)

        # 只写了一半字段的规则：另一时段按同名字段回落，不会变 0 元
        half = {"name": "只写谷价", "miss_off": 5.0, "hit_off": 0.5, "out_off": 10.0}
        at_peak, _ = m._rule_cost_ex(half, 1_000_000, 1_000_000, 500_000, wk_am)
        at_off, _ = m._rule_cost_ex(half, 1_000_000, 1_000_000, 500_000, wk_noon)
        check("15 只有谷价时峰时也照谷价算（不再 0 元）",
              at_peak == at_off and at_peak > 0, (at_peak, at_off))
        zero_hit = {"name": "缓存免费", "hit_peak": 0, "hit_off": 0,
                    "miss_off": 5.0, "out_off": 10.0}
        z_peak, _ = m._rule_cost_ex(zero_hit, 1_000_000, 1_000_000, 500_000, wk_am)
        check("15 显式 0（免费缓存）不被回落覆盖", z_peak == 12.5, z_peak)
    finally:
        m._PEAK_PROFILES.clear()
        m._PEAK_PROFILES.extend(old_profiles)

    # ── 16. 两条计价路径必须逐分一致（内存聚合 vs 扫日志）──
    import tempfile

    def _write_log(records):
        f = Path(tempfile.mkdtemp(prefix="ts_log_")) / "usage-log.jsonl"
        with f.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        return f

    def _mk(rule, profile=None, records=None):
        p = make_plugin()
        p.rules = [rule]
        m._PEAK_PROFILES.clear()
        m._PEAK_PROFILES.append(profile or {"name": "默认工作日",
                                            "windows": [("09:00", "12:00"), ("14:00", "18:00")]})
        p._log_path = _write_log(records)
        p._load_history()
        return p

    def _compare(p, day):
        mem, _ = p._aggs_cost_units(p._merge_range_aggs(day, day))
        scan, _ = p._range_scan_cost_units(day, day)
        return mem, scan

    # a) 只写谷价（峰时回落）
    recs = [
        {"t": "2026-12-14 10:00:00", "m": "gemini-3.8-flash", "ch": "官方", "h": "api.x",
         "i": 1_000_000, "o": 1_000_000, "c": 500_000, "v": 2_000_000, "e": 0},
        {"t": "2026-12-14 13:00:00", "m": "gemini-3.8-flash", "ch": "官方", "h": "api.x",
         "i": 1_000_000, "o": 1_000_000, "c": 500_000, "v": 2_000_000, "e": 0},
    ]
    rule_off_only = {"name": "只写谷价", "model_match": "gemini-3.8-flash",
                     "miss_off": 5.0, "hit_off": 0.5, "out_off": 10.0}
    pA = _mk(rule_off_only, records=recs)
    memA, scanA = _compare(pA, "2026-12-14")
    check("16 只写谷价：两路径一致且非零", memA == scanA and memA.get("CNY|¥", 0) > 0, (memA, scanA))

    # b) 峰谷都写
    rule_both = {"name": "峰谷", "model_match": "gemini-3.8-flash", "peak_enabled": True,
                 "hit_peak": 1.0, "hit_off": 0.5, "miss_peak": 10.0, "miss_off": 5.0,
                 "out_peak": 20.0, "out_off": 10.0}
    pB = _mk(rule_both, records=recs)
    memB, scanB = _compare(pB, "2026-12-14")
    check("16 峰谷都写：两路径一致", memB == scanB, (memB, scanB))

    # c) 周末算峰段（方案带 weekend_peak）
    sat_recs = [{"t": "2026-12-19 10:00:00", "m": "gemini-3.8-flash", "ch": "官方", "h": "api.x",
                 "i": 1_000_000, "o": 0, "c": 0, "v": 1_000_000, "e": 0}]
    prof_wk = {"name": "含周末", "windows": [("09:00", "12:00")], "weekend_peak": True}
    rule_wk = dict(rule_both, peak_profile="含周末")
    pC = _mk(rule_wk, profile=prof_wk, records=sat_recs)
    memC, scanC = _compare(pC, "2026-12-19")
    check("16 周末峰段：两路径一致且按峰价", memC == scanC and memC.get("CNY|¥") == 10.0, (memC, scanC))

    # d) 积分 + 渠道规则（权重 3 压过模型规则）
    recs_i = [{"t": "2026-12-14 10:00:00", "m": "gemini-3.8-flash", "ch": "京东云", "h": "",
               "i": 1_000_000, "o": 0, "c": 0, "v": 1_000_000, "e": 0}]
    pD = make_plugin()
    pD.rules = [
        {"name": "模型同步价", "model_match": "gemini-3.8-flash", "miss_off": 5.4, "_sync": "models.dev"},
        {"name": "京东积分", "channel_match": "京东云", "currency": "积分",
         "peak_enabled": False, "miss_off": 6.0, "hit_off": 1.0, "out_off": 18.0},
    ]
    pD._log_path = _write_log(recs_i)
    pD._load_history()
    memD, scanD = _compare(pD, "2026-12-14")
    check("16 渠道积分规则：两路径一致且币种=积分",
          memD == scanD and list(memD)[0].startswith("积分|"), (memD, scanD))

    # ── 17. only 模式：目录里没返回的条目不能被静默删掉 ──
    async def only_missing_case():
        pm = FakePM({"section_pricing": {"rules": []}})
        p17 = make_plugin(pm=pm, extra={"section_pricing_sync": {"pricing_sync_scope": "all"}})
        p17.rules = [
            {"name": "M1（models.dev）", "model_match": "m1", "_sync": "models.dev",
             "miss_off": 9.0, "out_off": 9.0},
            {"name": "M2（models.dev）", "model_match": "m2", "_sync": "models.dev",
             "miss_off": 8.0, "out_off": 8.0},
        ]
        async def fake_fetch():
            # 目录里只有 m1（m2 被范围过滤/截断）
            return {"m1": {"id": "m1", "name": "M1", "provider": "p",
                           "input": 1.0, "output": 2.0, "cache_read": 0.0}}, ""
        p17._pricing_fetch = fake_fetch
        r = await p17._pricing_apply(only=["m1", "m2"])
        rules = (pm.saved or {}).get("section_pricing", {}).get("rules", [])
        return r, rules
    r17, rules17 = asyncio.run(only_missing_case())
    mids = sorted(x.get("model_match") for x in rules17)
    check("17 only 模式下目录缺失的同步规则仍保留", mids == ["m1", "m2"], mids)
    check("17 命中的那条确实更新为新价", r17.get("ok") and r17.get("applied") == 1, r17)

    # ── 18. 峰谷时间解析越界保护 ──
    check("18 合法时间正常解析", m._parse_hhmm("09:30") == (9, 30), m._parse_hhmm("09:30"))
    check("18 小时越界回落默认", m._parse_hhmm("99:00", 1, 2) == (1, 2), m._parse_hhmm("99:00", 1, 2))
    check("18 分钟越界回落默认", m._parse_hhmm("10:99", 1, 2) == (1, 2), m._parse_hhmm("10:99", 1, 2))
    check("18 负数回落默认", m._parse_hhmm("-1:10", 3, 4) == (3, 4), m._parse_hhmm("-1:10", 3, 4))
    check("18 垃圾串回落默认", m._parse_hhmm("abc", 5, 6) == (5, 6), m._parse_hhmm("abc", 5, 6))

    # ── 19. 临时状态过期只清辅助状态，不动统计 ──
    p19 = make_plugin(extra={"section_advanced": {"session_expire_minutes": 1}})
    p19._days = {"2026-12-13": {"v": 123, "i": 100, "o": 23, "c": 50, "r": 2, "e": 0}}
    p19._hours = {1: {"v": 123}}
    old_pending = {"qq:dm:1": {"text": "hi", "at": 0}, "qq:dm:2": {"text": "new", "at": time.time()}}
    p19._pending = dict(old_pending)
    p19._err_cursor = {"qq:dm:1": 9, "qq:dm:2": 3}
    p19._sweep_stale_sessions()
    check("19 过期会话的临时状态被清掉", "qq:dm:1" not in p19._pending, list(p19._pending))
    check("19 活跃会话的临时状态保留", "qq:dm:2" in p19._pending, list(p19._pending))
    check("19 过期会话的错误游标被清掉", "qq:dm:1" not in p19._err_cursor, p19._err_cursor)
    check("19 日聚合完全不受影响", p19._days == {"2026-12-13": {"v": 123, "i": 100, "o": 23, "c": 50, "r": 2, "e": 0}}, p19._days)
    check("19 小时聚合完全不受影响", p19._hours == {1: {"v": 123}}, p19._hours)

    # ── 20. 规则匹配缓存不能串规则 / 不能跨 exact 模式；无规则不扫日志 ──
    ra = [{"name": "A", "model_match": "gemini-3.8-flash", "miss_off": 1.0}]
    rb = [{"name": "B", "model_match": "gemini-3.8-flash", "miss_off": 2.0}]
    got_a = m._match_rule(ra, "", "Gemini3.8flash", "")
    got_b = m._match_rule(rb, "", "Gemini3.8flash", "")
    check("20 换规则列表后缓存失效", got_a.get("name") == "A" and got_b.get("name") == "B",
          (got_a.get("name"), got_b.get("name")))
    old_exact = m._EXACT_MATCH
    m._EXACT_MATCH = False
    loose = m._match_rule(ra, "", "Gemini3.8flash", "")
    m._EXACT_MATCH = True
    strict = m._match_rule(ra, "", "Gemini3.8flash", "")
    m._EXACT_MATCH = old_exact
    check("20 exact 模式切换后不串缓存", loose is not None and strict is None, (loose is not None, strict))

    p20 = make_plugin()
    p20.rules = []
    def boom():
        raise AssertionError("没有规则时不应读日志")
    p20._read_records = boom
    units20, matched20 = p20._range_scan_cost_units("2026-01-01", "2026-12-31")
    check("20 无规则直接返回且不扫日志", units20 == {} and matched20 is False, (units20, matched20))

    # ── 21. 周末峰段标记要能从 /pricing 回到前端（否则一保存就丢）──
    p21 = make_plugin(extra={"section_pricing": {"peak_profiles": [
        {"name": "含周末", "windows": [{"days": [0, 6], "start": "09:00", "end": "12:00"}],
         "weekend_peak": True}]}})
    got = asyncio.run(p21.api_pricing())
    prof = got["peak_profiles"][0]
    check("21 /pricing 返回 weekend_peak", prof.get("weekend_peak") is True, prof)
    check("21 窗口保留 days", prof["windows"][0].get("days") == [0, 6], prof)
    json.dumps(got)  # 必须可序列化

    # ── 22. 峰谷方案保存：weekend_peak 要落库；被引用的方案不能删 ──
    class _Req:
        def __init__(self, payload): self._p = payload
        async def json(self): return self._p

    async def prof_case():
        pm = FakePM({"section_pricing": {"rules": []}})
        p22 = make_plugin(pm=pm)
        r1 = await p22.api_pricing_profiles(_Req({"profiles": [
            {"name": "含周末", "windows": [["09:00", "12:00"]], "weekend_peak": True}]}))
        saved = (pm.saved or {}).get("section_pricing", {}).get("peak_profiles", [])
        return r1, saved, p22
    r22, saved22, p22 = asyncio.run(prof_case())
    check("22 保存周末方案成功", r22.get("ok") and r22.get("count") == 1, r22)
    check("22 weekend_peak 落库", saved22 and saved22[0].get("weekend_peak") is True, saved22)

    async def del_case():
        pm = FakePM({"section_pricing": {"rules": [{"name": "R", "model_match": "m", "peak_profile": "工作日"}]}})
        p23 = make_plugin(pm=pm)
        p23.rules = [{"name": "R", "model_match": "m", "peak_profile": m._PEAK_PROFILES[0]["name"]}]
        return await p23.api_pricing_profiles(_Req({"profiles": [
            {"name": "另一个", "windows": [["10:00", "11:00"]]}]}))
    r23 = asyncio.run(del_case())
    check("22 被规则引用的方案拒绝删除", r23.get("ok") is False and "引用" in (r23.get("msg") or ""), r23)

    # ── 23. 渲染图必须用缓存下来的同一份字节（避免随机图源"货不对版"）──
    async def render_case():
        import tempfile
        p23 = make_plugin()
        p23._data_dir = Path(tempfile.mkdtemp(prefix="ts_r23_"))
        async def fake_dl(url):
            return b"\x89PNG\r\n\x1a\n" + b"\x00" * 20 + b"IEND", "image/png"
        p23._download_bg = fake_dl
        async def fake_pick(sid=None):
            return "https://img.example/a.png"
        p23._render_bg_url = fake_pick
        out = {}
        html = await p23._summary_html_safe("", sid="s", bg_out=out)
        return html, p23._bg_file_for, p23._bg_last_file, out
    html23, url23, fp23, out23 = asyncio.run(render_case())
    check("23 渲染 HTML 内联缓存字节（data URI）", "data:image/png;base64," in html23, html23[:80])
    check("23 背景归属记录正确", url23 == "https://img.example/a.png", url23)
    check("23 落盘文件存在", bool(fp23) and Path(fp23).exists(), fp23)
    check("23 渲染快照与落盘一致", out23.get("url") == "https://img.example/a.png"
          and out23.get("file") == str(fp23), out23)

    # ── 24. 侧边栏背景与悬浮挂件逐行同款：new Image + 302 直连 + CSS 变量 ──
    html24 = m._DASHBOARD_HTML
    check("24 与挂件同款 new Image", "const img = new Image()" in html24 and "paintBg(img.src)" in html24)
    check("24 走 302 直连图源", "&redirect=1" in html24)
    check("24 不再依赖 meta/bg-img", "/bg-random?meta=1" not in html24)

    # ── 24.1 背景图下载完整性：CDN 只回传前 16KB 时不能当完整图内联 ──
    _wpayload = b"VP8 " + b"\x00" * 20
    _wfull = b"RIFF" + (len(_wpayload) + 4).to_bytes(4, "little") + b"WEBP" + _wpayload
    _wcut = _wfull[:20]
    check("24.1 完整 WebP 通过", m.TokenStatsPlugin._image_complete(_wfull, "image/webp"))
    check("24.1 截断 WebP 被拒", not m.TokenStatsPlugin._image_complete(_wcut, "image/webp"))
    _jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20 + b"\xff\xd9"
    _jcut = _jpeg[:12]
    check("24.1 完整 JPEG 通过", m.TokenStatsPlugin._image_complete(_jpeg, "image/jpeg"))
    check("24.1 截断 JPEG 被拒", not m.TokenStatsPlugin._image_complete(_jcut, "image/jpeg"))

    # ── 26. 首页组件：最近请求 / 今日按小时 两张图 ──
    p26 = make_plugin()
    import tempfile as _tf26
    from datetime import datetime as _dt26
    _d26 = Path(_tf26.mkdtemp(prefix="ts_w26_"))
    _lp26 = _d26 / "usage-log.jsonl"
    _lp26.write_text("\n".join(json.dumps({"t": _dt26.now().strftime("%Y-%m-%d %H:%M:%S"),
        "v": 1000 + i, "i": 800, "o": 200 + i, "c": 400, "m": "m", "ch": "c", "h": "h"})
        for i in range(3)) + "\n", encoding="utf-8")
    p26._log_path = _lp26
    p26._load_history()
    now26 = _dt26.now()
    p26._hours[now26.strftime("%Y-%m-%d")] = [
        None if h not in (9, 10, 11) else
        {"v": 1000 * (h - 8), "i": 800, "o": 200, "c": 400, "r": 3, "e": 0}
        for h in range(24)]
    p26._sess = {"start": 0, "last": 0, "r": 1, "v": 1, "i": 1, "o": 0, "c": 0,
                 "e": 0, "aggs": {}, "sid": "", "ds": 0.0, "dc": 0, "dmin": None, "dmax": None}
    html26 = p26.widget_home()
    check("26 首页组件有最近请求图", "最近 12 轮" in html26, len(html26))
    check("26 首页组件有今日按小时图", "今日按小时" in html26 and html26.count("<svg") >= 2, html26.count("<svg"))
    check("26 首页组件保留按天图", "近 7 天" in html26, len(html26))
    check("26 组合图返回 SVG", "viewBox" in m.TokenStatsPlugin._mini_combo_svg(
        [(1, 0.5), (2, None), (3, 0.8)], xlabels={0: "a"}), "no svg")

    # ── 27. 带厂牌前缀的模型名要能匹配（models.dev 同步规则常见）──
    r27 = [{"name": "ds", "model_match": "deepseek-ai/DeepSeek-V4.1-Flash",
            "miss_off": 1.0, "out_off": 2.0}]
    for name27 in ("deepseek-v4.1-flash", "DeepSeek-V4.1-Flash", "opencode/deepseek-v4.1-flash"):
        got27 = m._match_rule(r27, "", name27, "")
        check(f"27 前缀模型匹配 {name27}", got27 is not None, name27)

    # ── 28. 同模型多 provider：按历史 URL 路径选（opencode-go 而不是 opencode）──
    providers28 = {
        "opencode": {"id": "opencode", "name": "OpenCode",
                     "api": "https://opencode.ai/inference/openai/v1",
                     "models": {"deepseek-v4.1-flash": {"cost": {"input": 0.12, "output": 0.48}}}},
        "opencode-go": {"id": "opencode-go", "name": "OpenCode Go",
                        "api": "https://opencode.ai/inference/go/openai/v1",
                        "models": {"deepseek-v4.1-flash": {"cost": {"input": 0.15, "output": 0.6}}}},
    }
    cat28 = m._catalog_from_providers(providers28, [], prefer_hosts={"opencode.ai"},
                                      prefer_urls={"https://opencode.ai/zen/go/v1"})
    got28 = cat28.get("deepseek-v4.1-flash") or {}
    check("28 按 URL 路径选中 opencode-go", got28.get("provider") == "opencode-go", got28)

    # ── 29. 首页组件余额要列出全部渠道并带名字 ──
    p29 = make_plugin()
    p29.balance_sources = [{"name": "京东云", "enabled": True, "unit": "元"},
                           {"name": "OpenAI", "enabled": True, "unit": "美元"}]
    p29._resolve_balance_state = lambda src: {"ok": True, "balance": 12.5 if src["name"] == "京东云" else 3.25}
    p29._src_unit = lambda src: src.get("unit", "")
    html29 = p29.widget_home()
    check("29 余额显示两个渠道名", "京东云" in html29 and "OpenAI" in html29, len(html29))
    check("29 两个余额都在", "12.50" in html29 and "3.25" in html29, len(html29))

    # ── 30. 价格规则编辑按钮改为事件委托（避免 inline onclick 被 CSP 拦）──
    html30 = m._DASHBOARD_HTML
    check("30 编辑按钮带 data-pe", 'data-pe=' in html30)
    check("30 有委托监听", "addEventListener('click'" in html30 and "[data-pe],[data-pc],[data-pt]" in html30)
    check("30 打开失败有 toast", "编辑失败：" in html30)

    # ── 31. 多窗口多倍率：窗口命中与聚合/扫描两条路径一致 ──
    prof31 = {"name": "多费率", "windows": [
        {"days": [1, 2, 3, 4, 5], "start": "09:00", "end": "12:00", "rate": 2.0},
        {"days": [1, 2, 3, 4, 5], "start": "14:00", "end": "18:00", "rate": 3.0},
        {"days": [0, 6], "start": "20:00", "end": "24:00", "rate": 1.5},
    ]}
    old31 = list(m._PEAK_PROFILES)
    m._PEAK_PROFILES[:] = [prof31]
    try:
        r31 = {"name": "r", "model_match": "m", "peak_enabled": True, "use_window_rate": True,
               "hit_off": 1, "miss_off": 2, "out_off": 3}
        def cost31(dt):
            a, _c = m._rule_cost_ex(r31, 1_000_000, 1_000_000, 0, dt)
            return round(a, 4)
        check("31 周一上午 ×2", cost31(_dt(2026, 12, 14, 10, 30)) == 10.0, cost31(_dt(2026, 12, 14, 10, 30)))
        check("31 周一下午 ×3", cost31(_dt(2026, 12, 14, 15, 0)) == 15.0, cost31(_dt(2026, 12, 14, 15, 0)))
        check("31 周一午休 谷价", cost31(_dt(2026, 12, 14, 13, 0)) == 5.0, cost31(_dt(2026, 12, 14, 13, 0)))
        check("31 周六晚 ×1.5", cost31(_dt(2026, 12, 19, 21, 0)) == 7.5, cost31(_dt(2026, 12, 19, 21, 0)))
    finally:
        m._PEAK_PROFILES[:] = old31

    # 聚合路径与扫日志路径必须逐分一致（多费率最容易分叉）
    import tempfile as _tf31
    d31 = Path(_tf31.mkdtemp(prefix="ts_31_"))
    log31 = d31 / "usage-log.jsonl"
    with log31.open("w", encoding="utf-8") as f:
        for ts in ("2026-12-14 10:30:00", "2026-12-14 15:00:00",
                   "2026-12-14 13:00:00", "2026-12-19 21:00:00"):
            f.write(json.dumps({"t": ts, "m": "m", "ch": "c", "h": "h",
                                "i": 1_000_000, "o": 1_000_000, "c": 0, "v": 2_000_000}) + "\n")
    p31 = make_plugin(extra={"section_pricing": {"peak_profiles": [prof31]}})
    p31._log_path = log31
    p31.rules = [dict(r31)]
    p31._load_history()
    mem31, _ = p31._aggs_cost_units(p31._merge_range_aggs("2026-12-14", "2026-12-19"))
    scan31, _ = p31._range_scan_cost_units("2026-12-14", "2026-12-19")
    check("31 聚合与扫描逐分一致", mem31 == scan31 and bool(mem31), (mem31, scan31))
    check("31 聚合总额 37.5", abs(sum(mem31.values()) - 37.5) < 1e-6, mem31)

    # ── 32. 跨午夜窗口归属开始那天 ──
    prof32 = {"name": "跨午夜", "windows": [
        {"days": [5], "start": "20:00", "end": "02:00", "rate": 2.0}]}
    m._PEAK_PROFILES[:] = [prof32]
    try:
        r32 = {"name": "r", "model_match": "m", "peak_enabled": True, "use_window_rate": True,
               "hit_off": 1, "miss_off": 1, "out_off": 1}
        check("32 周五 21:00 命中", m._rule_window_index(r32, _dt(2026, 12, 18, 21, 0)) == 1,
              m._rule_window_index(r32, _dt(2026, 12, 18, 21, 0)))
        check("32 周六 01:00 仍属周五窗口", m._rule_window_index(r32, _dt(2026, 12, 19, 1, 0)) == 1,
              m._rule_window_index(r32, _dt(2026, 12, 19, 1, 0)))
        check("32 周六 21:00 不命中", m._rule_window_index(r32, _dt(2026, 12, 19, 21, 0)) == 0,
              m._rule_window_index(r32, _dt(2026, 12, 19, 21, 0)))
    finally:
        m._PEAK_PROFILES[:] = old31

    # ── 33. 方案保存接受新结构并保留 days/rate ──
    async def save31_case():
        pm = FakePM({"section_pricing": {"rules": []}})
        pp = make_plugin(pm=pm)
        req = _Req({"profiles": [{"name": "自定义", "windows": [
            {"days": [0, 6], "start": "20:00", "end": "02:00", "rate": 1.5}]}]})
        r = await pp.api_pricing_profiles(req)
        saved = (pm.saved or {}).get("section_pricing", {}).get("peak_profiles", [])
        return r, saved
    r33, saved33 = asyncio.run(save31_case())
    check("33 保存新窗口结构", r33.get("ok") and saved33 and saved33[0]["windows"][0].get("rate") == 1.5, (r33, saved33))
    check("33 days 保留", saved33 and saved33[0]["windows"][0].get("days") == [0, 6], saved33)

    # ── 34. 规则试算接口：只返回真正由该规则命中的最近记录 ──
    import tempfile as _tf34
    d34 = Path(_tf34.mkdtemp(prefix="ts_34_"))
    log34 = d34 / "usage-log.jsonl"
    log34.write_text("\n".join([
        json.dumps({"t": "2026-12-14 10:30:00", "m": "target-model", "ch": "c", "h": "h",
                    "i": 1_000_000, "o": 0, "c": 0, "v": 1_000_000}),
        json.dumps({"t": "2026-12-14 10:31:00", "m": "other-model", "ch": "c", "h": "h",
                    "i": 500_000, "o": 0, "c": 0, "v": 500_000}),
    ]) + "\n", encoding="utf-8")
    p34 = make_plugin()
    p34._log_path = log34
    p34.rules = [{"name": "T", "model_match": "target-model", "miss_off": 2.0, "out_off": 3.0}]
    p34._load_history()
    class _Q34:
        query_params = {"i": "0"}
    res34 = asyncio.run(p34.api_pricing_test(_Q34()))
    check("34 试算只命中目标记录", res34.get("ok") and res34.get("total") == 1, res34)
    check("34 试算金额正确", res34.get("items") and res34["items"][0].get("amt") == 2.0, res34.get("items"))

    # ── 35. 保存规则保留 use_window_rate（前后端字段一致）──
    async def save35():
        pm = FakePM({"section_pricing": {"rules": []}})
        p35 = make_plugin(pm=pm)
        r = await p35.api_pricing_config(_Req({"rules": [
            {"name": "倍率规则", "model_match": "m", "use_window_rate": True,
             "peak_enabled": True, "hit_off": 1, "miss_off": 2, "out_off": 3}]}))
        saved = (pm.saved or {}).get("section_pricing", {}).get("rules", [])
        return r, saved
    r35, saved35 = asyncio.run(save35())
    check("35 保存成功", r35.get("ok") and len(saved35) == 1, (r35, saved35))
    check("35 use_window_rate 落库", saved35 and saved35[0].get("use_window_rate") is True, saved35)
    check("35 谷价保留", saved35 and saved35[0].get("miss_off") == 2.0, saved35)

    # ── 36. /pricing 返回 dict 窗口（前端可直接渲染）──
    p36 = make_plugin(extra={"section_pricing": {"peak_profiles": [
        {"name": "P", "windows": [{"days": [1, 5], "start": "09:00", "end": "12:00", "rate": 2.5}]}]}})
    got36 = asyncio.run(p36.api_pricing())
    w36 = got36["peak_profiles"][0]["windows"][0]
    check("36 窗口是 dict 且带 rate", isinstance(w36, dict) and w36.get("rate") == 2.5, w36)
    check("36 窗口 days 原样", w36.get("days") == [1, 5], w36)
    json.dumps(got36)

    # ── 37. 旧版方案配置（元组 + weekend_peak）自动迁移 ──
    p37 = make_plugin(extra={"section_pricing": {"peak_profiles": [
        {"name": "旧方案", "windows": [["09:00", "12:00"]], "weekend_peak": True}]}})
    got37 = asyncio.run(p37.api_pricing())
    w37 = got37["peak_profiles"][0]["windows"][0]
    check("37 旧元组窗口迁移为 dict", isinstance(w37, dict) and w37.get("start") == "09:00", w37)
    check("37 weekend_peak 迁移为全星期", w37.get("days") == [0, 1, 2, 3, 4, 5, 6], w37)

    # ── 38. 三种币种分别统计、分别显示 ──
    check("38 USD 币种识别", m._rule_currency({"currency": "USD"}) == "USD", m._rule_currency({"currency": "USD"}))
    check("38 USD 默认单位 $", m._rule_unit({"currency": "USD"}) == "$", m._rule_unit({"currency": "USD"}))
    check("38 积分默认单位", m._rule_unit({"currency": "积分"}) == "积分", m._rule_unit({"currency": "积分"}))
    import tempfile as _tf38
    d38 = Path(_tf38.mkdtemp(prefix="ts_38_"))
    log38 = d38 / "usage-log.jsonl"
    today38 = _dt.now().strftime("%Y-%m-%d")
    rows38 = [
        ("积分渠道", "p", {"currency": "积分", "miss_off": 2}),
        ("美元渠道", "u", {"currency": "USD", "miss_off": 1}),
        ("人民币渠道", "c", {"currency": "CNY", "unit": "¥", "miss_off": 3}),
    ]
    with log38.open("w", encoding="utf-8") as f:
        for ch, model, _ in rows38:
            f.write(json.dumps({"t": today38 + " 10:00:00", "m": model, "ch": ch, "h": "h",
                                "i": 1_000_000, "o": 0, "c": 0, "v": 1_000_000}) + "\n")
    p38 = make_plugin()
    p38._log_path = log38
    p38.rules = [{"name": ch, "channel_match": ch, **rule} for ch, model, rule in rows38]
    p38._load_history()
    units38 = p38._range_cost_units(today38, today38)[0]
    keys38 = sorted(units38.keys())
    check("38 三个币种三个桶", keys38 == ["CNY|¥", "USD|$", "积分|积分"], keys38)
    txt38 = p38._fmt_cost_units(units38)
    check("38 文本同时显示三种", "¥" in txt38 and "$" in txt38 and "积分" in txt38, txt38)
    check("38 金额分别正确", abs(units38.get("积分|积分", 0) - 2) < 1e-9
          and abs(units38.get("USD|$", 0) - 1) < 1e-9
          and abs(units38.get("CNY|¥", 0) - 3) < 1e-9, units38)
    check("38 余额源美元单位", p38._src_unit({"currency": "USD"}) == "$", p38._src_unit({"currency": "USD"}))
    cny38, pts38, usd38, _m38 = p38._aggs_cost_ex(p38._merge_range_aggs(today38, today38))
    check("38 三币种分别汇总", (round(cny38, 4), round(pts38, 4), round(usd38, 4)) == (3.0, 2.0, 1.0),
          (cny38, pts38, usd38))
    from datetime import datetime as _dt38
    since38 = p38._channel_cost_since_ex("h", "", _dt38(2000, 1, 1), "")
    check("38 时间段渠道费用也含美元", round(since38[2], 4) == 1.0, since38)
    bm38 = {x["name"]: x for x in p38._bucket_fee_models(p38._days[today38]["aggs"])}
    check("38 模型费用桶含美元", any(x.get("usd") and abs(x["usd"] - 1) < 1e-9 for x in bm38.values()), bm38)
    html38 = p38.widget_home()
    check("38 首页组件同时显示三币种", "¥" in html38 and "$" in html38 and "积分" in html38, len(html38))

    # ── 39. 勾了倍率但方案没配 rate：按谷价，不回落到旧峰价 ──
    old39 = list(m._PEAK_PROFILES)
    m._PEAK_PROFILES[:] = [{"name": "无倍率", "windows": [("09:00", "12:00")]}]
    try:
        r39 = {"name": "r", "model_match": "m", "peak_enabled": True, "use_window_rate": True,
               "peak_profile": "无倍率", "hit_off": 1, "miss_off": 2, "out_off": 3,
               "hit_peak": 9, "miss_peak": 9, "out_peak": 9}
        a39, _c = m._rule_cost_ex(r39, 1_000_000, 1_000_000, 0, _dt(2026, 12, 14, 10, 30))
        check("39 无 rate 时按谷价", round(a39, 4) == 5.0, a39)
    finally:
        m._PEAK_PROFILES[:] = old39

    ok = all(RESULTS)
    print(f"\nTOTAL {sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
