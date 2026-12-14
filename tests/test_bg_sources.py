# -*- coding: utf-8 -*-
"""随机背景图源：链路、降级、R18 权限、接口契约。

不依赖网络（JSON 源用桩），只锁行为：
  B1 默认链路顺序 = alcy → r10086 → loliapi → picre（按实测延迟）
  B2 指定源排最前，其余仍作降级
  B3 R18 链路 = JSON 源在前，普通图垫底（永不把普通图当 R18 用）
  B4 池子命中时零网络调用；index=None 随机、给值按位取（失败重试换源）
  B5 R18 需要「总开关 + 会话白名单前缀匹配」，缺一不可
  B6 /bg-random：代理下发 200、抓取失败回落 302、禁用/全失败 204
  B7 /bg-config：字段齐全，且不泄露图片直链

Run:
  KIRA_FW=/path/to/KiraAI python3 tests/test_bg_sources.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

os.makedirs("/tmp/ts_bg/data", exist_ok=True)
os.chdir("/tmp/ts_bg")

FW = os.environ.get("KIRA_FW") or os.environ.get("KIRA_FRAMEWORK_PATH")
if not FW or not os.path.isdir(os.path.join(FW, "core")):
    print("⚠ [SKIP] 需要 KiraAI 框架源码（设 KIRA_FW=/path/to/KiraAI）")
    raise SystemExit(0)
sys.path.insert(0, FW)

# 以包名加载（与框架一致）
if "plugins" not in sys.modules:
    import types

    pkg = types.ModuleType("plugins")
    pkg.__path__ = [str(ROOT.parent)]
    sys.modules["plugins"] = pkg
import importlib  # noqa: E402
import types  # noqa: E402

_alias = "plugins._ts_bg_under_test"
if _alias not in sys.modules:
    mod = types.ModuleType(_alias)
    mod.__path__ = [str(ROOT)]
    sys.modules[_alias] = mod
main_mod = importlib.import_module(f"{_alias}.main")

RESULTS = []


def check(label, cond, detail=""):
    RESULTS.append(bool(cond))
    print(("  PASS  " if cond else "  FAIL  ") + label + ((" — " + str(detail)) if detail else ""))


def make_plugin(**bg):
    cfg = {"section_background": bg} if bg else {}
    ctx = SimpleNamespace(config=SimpleNamespace(get_config=lambda *a, **k: None))
    return main_mod.TokenStatsPlugin(ctx, cfg)


def filt(chain):
    return [c[1] for c in chain]


class FakeReq:
    def __init__(self, **q):
        self.query_params = q


def resp_status(resp):
    return getattr(resp, "status_code", None)


def resp_location(resp):
    return getattr(resp, "headers", {}).get("location", "")


def main():
    # B1 默认链路
    p = make_plugin()
    sfw = filt(p._bg_chain(False))
    check("B1 普通链路顺序 = alcy→r10086→loliapi→picre",
          sfw == ["alcy", "r10086", "loliapi", "picre"], sfw)
    check("B1 R18 关闭时链路里没有 JSON 源",
          all(x not in sfw for x in ("lolicon", "purrbot", "nekos")), sfw)

    # B2 指定源前置
    p2 = make_plugin(bg_source="loliapi")
    c2 = filt(p2._bg_chain(False))
    check("B2 指定源排最前", c2[0] == "loliapi", c2)
    check("B2 其余源仍保留作降级", set(c2) == set(sfw), c2)

    # B3 R18 链路
    r18 = filt(p._bg_chain(True))
    check("B3 R18 链路以 JSON 源开头",
          r18[:3] == ["lolicon", "purrbot", "nekos"], r18)
    check("B3 R18 链路末尾仍有普通图兜底",
          set(sfw).issubset(set(r18)), r18)

    # B4 池子：命中不联网
    async def b4():
        p3 = make_plugin()
        calls = {"n": 0}

        async def fake_fetch(url, path):
            calls["n"] += 1
            return "https://cdn.example/x.jpg"

        p3._bg_fetch_json = fake_fetch
        u1 = await p3._bg_pick()
        check("B4 普通源零网络（图片直出，浏览器自己加载）", calls["n"] == 0, calls["n"])
        check("B4 返回的是已知图源 URL", u1 in [c[2] for c in p3._bg_chain(False)], u1)
        pick = [await p3._bg_pick(index=i) for i in range(4)]
        check("B4 index 按位取（重试换源）",
              len(set(pick)) == 4, pick)
        # R18：第一次解析后进池，第二次不再调用
        p3.r18 = True
        u2 = await p3._bg_pick(r18=True)
        n_after_first = calls["n"]
        u3 = await p3._bg_pick(r18=True)
        check("B4 R18 解析一次后走缓存", n_after_first == 1 and calls["n"] == 1,
              f"first={n_after_first} now={calls['n']}")
        check("B4 R18 返回 JSON 源解析结果", u2 == "https://cdn.example/x.jpg" and u3 == u2, (u2, u3))

    asyncio.run(b4())

    # B5 R18 权限
    p4 = make_plugin(enable_r18=False, r18_sessions="qq:dm:1")
    check("B5 总开关关闭 ⇒ 拒绝", p4._r18_allowed_for("qq:dm:1") is False)
    p5 = make_plugin(enable_r18=True, r18_sessions="")
    check("B5 白名单为空 ⇒ 拒绝", p5._r18_allowed_for("qq:dm:1") is False)
    p6 = make_plugin(enable_r18=True, r18_sessions="qq:dm:1\nqq:gm:99")
    check("B5 精确命中 ⇒ 允许", p6._r18_allowed_for("qq:dm:1") is True)
    check("B5 前缀命中 ⇒ 允许", p6._r18_allowed_for("qq:gm:9999") is True)
    check("B5 未命中 ⇒ 拒绝", p6._r18_allowed_for("qq:gm:1234") is False)
    check("B5 sid 为空 ⇒ 拒绝", p6._r18_allowed_for(None) is False)

    # B6 /bg-random
    async def b6():
        import tempfile
        p7 = make_plugin()
        p7._data_dir = Path(tempfile.mkdtemp(prefix="ts_b6_"))
        async def fake_dl(url):
            return b"\x89PNGbody", "image/png"
        p7._download_bg = fake_dl
        r = await p7.api_bg_random(FakeReq())
        check("B6 服务端代理下发 200", resp_status(r) == 200, resp_status(r))
        check("B6 返回的正是抓到的字节", getattr(r, "body", b"") == b"\x89PNGbody",
              len(getattr(r, "body", b"")))
        check("B6 禁止缓存", "no-store" in str(getattr(r, "headers", {})).lower())
        check("B6 记录当前图 URL（下载用）",
              p7._bg_file_for == p7._bg_last_served and p7._bg_is_served(p7._bg_last_served),
              (p7._bg_file_for, p7._bg_last_served))

        # 抓取失败：回落 302，至少还有图
        p7b = make_plugin()
        async def dead_dl(url):
            return b"", ""
        p7b._download_bg = dead_dl
        r0 = await p7b.api_bg_random(FakeReq())
        check("B6 抓取失败回落 302", resp_status(r0) == 302 and resp_location(r0).startswith("http"),
              (resp_status(r0), resp_location(r0)))
        check("B6 回落时也登记 URL", p7b._bg_is_served(resp_location(r0)), resp_location(r0))

        p8 = make_plugin(enable_online_bg=False)
        r2 = await p8.api_bg_random(FakeReq())
        check("B6 关闭在线背景 ⇒ 204（前端保持纯色）", resp_status(r2) == 204, resp_status(r2))

        p9 = make_plugin()
        async def dead(url, path):
            return ""
        p9._bg_fetch_json = dead
        p9._bg_seed_pool = lambda key, r18, o="any": []   # 模拟所有源都不可用
        p9._bg_chain = lambda r18=False, o="any": [("json", "x", "http://x", ("a",))]
        r3 = await p9.api_bg_random(FakeReq())
        check("B6 全部源失败 ⇒ 204（不抛异常）", resp_status(r3) == 204, resp_status(r3))

    asyncio.run(b6())

    # B7 /bg-config
    async def b7():
        p10 = make_plugin(enable_r18=True, refresh_seconds=120)
        cfg = await p10.api_bg_config()
        check("B7 字段齐全",
              set(cfg) >= {"enabled", "r18_allowed", "interval", "source", "sources"}, sorted(cfg))
        check("B7 间隔/开关透传", cfg["interval"] == 120 and cfg["r18_allowed"] is True, cfg)
        blob = str(cfg)
        check("B7 不下发图片直链", "http" not in blob, blob[:120])

    asyncio.run(b7())

    # ── R：渲染链路 ─────────────────────────────────────────
    async def r_all():
        import time as _t

        base = Path("/tmp/ts_bg/data")
        base.mkdir(parents=True, exist_ok=True)

        off = make_plugin(enable_online_bg=False)
        off._data_dir = base
        check("R1 关闭在线背景 ⇒ 渲染无背景（纯色，不会等超时）",
              await off._render_bg_url() == "")

        on = make_plugin()
        on._data_dir = base
        png = base / "bg_custom.jpg"
        png.write_bytes(b"\xff\xd8\xff\xd9")
        try:
            uri = await on._render_bg_url()
            check("R2 自定义背景 ⇒ data URI 内联（渲染不依赖外网）",
                  uri.startswith("data:image/jpeg;base64,"), uri[:32])
        finally:
            png.unlink(missing_ok=True)

        url = await on._render_bg_url()
        check("R3 在线背景 ⇒ 图源直链", url.startswith("http"), url[:60])

        # R4 热路径（池子命中）不应有任何 await 网络
        t0 = _t.perf_counter()
        for _ in range(500):
            await on._bg_pick()
        us = (_t.perf_counter() - t0) / 500 * 1e6
        check(f"R4 热路径开销 {us:.0f}µs/次（< 500µs）", us < 500, f"{us:.0f}µs")

        # R5 R18 只对白名单会话生效
        gate = make_plugin(enable_r18=True, r18_sessions="qq:dm:42")
        gate._data_dir = base
        async def fake_fetch(u, path):
            return "https://cdn.example/r18.jpg"
        gate._bg_fetch_json = fake_fetch
        check("R5 白名单会话渲染走 R18 源",
              (await gate._render_bg_url("qq:dm:42")).endswith("r18.jpg"))
        other = await gate._render_bg_url("qq:gm:1")
        check("R5 非白名单会话仍用普通图", "cdn.example" not in other, other[:50])

    asyncio.run(r_all())

    # ── P：页面与图标静态契约 ────────────────────────────────
    html = main_mod._DASHBOARD_HTML
    check("P1 看板不再引用旧图床", "astrdark" not in html)
    check("P1 看板改用 /bg-random", "/bg-random?meta=1" in html or "/bg-random?t=" in html)
    check("P1 看板有 SVG 图标雪碧图", 'id="i-spark"' in html and 'id="i-image"' in html)
    emo = [c for c in "👕🖼🚫📷🤖⚡⚠✓⧉📌" if c in html]
    check("P1 看板无 emoji 图标", not emo, emo)
    check("P1 R18 按钮默认隐藏（由 /bg-config 决定）",
          'id="r18Btn"' in html and "display:none" in html)

    whet = main_mod._WIDGET_HTML
    check("P2 挂件改用 /bg-random", "/bg-random?t=" in whet)
    check("P2 挂件有 SVG 图标", 'id="i-spark"' in whet and 'id="i-pin"' in whet)
    emo2 = [c for c in "👕🖼🚫📷🤖⚡⚠✓⧉📌" if c in whet]
    check("P2 挂件无 emoji 图标", not emo2, emo2)

    for f in ("assets/menu.svg", "assets/menu-widget.svg"):
        fp = ROOT / f
        txt = fp.read_text(encoding="utf-8") if fp.exists() else ""
        check(f"P3 {f} 存在且使用 currentColor",
              fp.exists() and "currentColor" in txt and "<svg" in txt)

    # ── B8 系统代理探测（JSON 源在云主机/容器里常需走代理）──
    saved = {k: os.environ.pop(k, None) for k in
             ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy")}
    try:
        check("B8 无代理环境返回 None", main_mod._bg_proxy_url() is None)
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:7890"
        check("B8 读取 HTTPS_PROXY",
              main_mod._bg_proxy_url() == "http://127.0.0.1:7890", main_mod._bg_proxy_url())
        del os.environ["HTTPS_PROXY"]
        os.environ["all_proxy"] = "socks5://127.0.0.1:1080"
        check("B8 兼容小写 all_proxy",
              main_mod._bg_proxy_url() == "socks5://127.0.0.1:1080", main_mod._bg_proxy_url())
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    # ── B9 下载必须与"当前展示的那张"一致（货要对版）──
    async def b9():
        import tempfile
        p10 = make_plugin()
        p10._data_dir = Path(tempfile.mkdtemp(prefix="ts_b9_"))
        calls = {"u": ""}
        async def fake_dl(url):
            calls["u"] = url
            return b"\xff\xd8fakejpeg", "image/jpeg"
        p10._download_bg = fake_dl
        # 1) /bg-random 代理下发一张 → 记录为已下发并落盘
        r = await p10.api_bg_random(FakeReq())
        served = p10._bg_last_served
        check("B9 /bg-random 登记已下发 URL", bool(served) and p10._bg_is_served(served), served)
        check("B9 代理下发后缓存归属正确", p10._bg_file_for == served, p10._bg_file_for)
        calls["u"] = ""
        r2 = await p10.api_bg_file(FakeReq(u=served))
        check("B9 下载直接返回缓存，不再打图源", calls["u"] == "", calls["u"])
        check("B9 返回 200 且内容一致",
              resp_status(r2) in (None, 200) and getattr(r2, "body", b"") == b"\xff\xd8fakejpeg",
              (resp_status(r2), len(getattr(r2, "body", b""))))

        # 2) 未下发过的 URL ⇒ 400，且不会去下载（防任意 URL 代理）
        calls["u"] = ""
        r3 = await p10.api_bg_file(FakeReq(u="https://evil.example/x.jpg"))
        check("B9 未登记的 u= 直接 400", resp_status(r3) == 400, resp_status(r3))
        check("B9 未登记的 u= 不会发起下载", calls["u"] == "", calls["u"])

    asyncio.run(b9())

    # ── B10 bot 路径：只有缓存字节确实来自这张图时才记录 URL ──
    async def b10():
        import tempfile
        p11 = make_plugin()
        p11._data_dir = Path(tempfile.mkdtemp(prefix="ts_b10_"))
        async def ok_dl(url):
            return b"\x89PNGdata", "image/png"
        p11._download_bg = ok_dl
        fp = await p11._cache_bg_bytes("https://a.example/1.png")
        got = (bool(fp), p11._bg_file_for)
        async def bad_dl(url):
            return b"", ""
        p11._download_bg = bad_dl
        fp2 = await p11._cache_bg_bytes("https://a.example/2.png")
        return got, (fp2, p11._bg_file_for)

    (ok1, url1), (fp2, url2) = asyncio.run(b10())
    check("B10 缓存成功 ⇒ 记录对应 URL", ok1 and url1 == "https://a.example/1.png", (ok1, url1))
    check("B10 缓存失败 ⇒ 清空 URL（不沿用上一张）", fp2 == "" and url2 == "", (fp2, url2))

    # ── B11 背景库：保留最近 N 张、旧单文件迁移、URL 反查 ──
    def b11_legacy():
        import tempfile, time as _t
        d = Path(tempfile.mkdtemp(prefix="ts_b11_"))
        p11 = make_plugin(); p11._data_dir = d
        now = _t.time()
        for name, age in (("bg_last.png", 600), ("bg_last.jpg", 0), ("bg_last.webp.tmp", 7200)):
            f = d / name; f.write_bytes(b"x"); os.utime(f, (now - age, now - age))
        p11._cleanup_bg_files()
        return (sorted(x.name for x in d.glob("bg_last.*")),
                sorted(x.name for x in (d / "bg").glob("bg_*.*")),
                len(p11._bg_index))
    legacy_left, lib_files, idx_len = b11_legacy()
    check("B11 旧版单文件被迁移，不再残留", legacy_left == [], legacy_left)
    check("B11 迁移后库中恰好一张", len(lib_files) == 1 and idx_len == 1, (lib_files, idx_len))
    check("B11 迁移文件来自最新那张", lib_files and lib_files[0].endswith(".jpg"), lib_files)

    def b11_keep():
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="ts_b11k_"))
        p = make_plugin(); p._data_dir = d; p.bg_keep = 5
        for i in range(30):
            p._save_bg_data(b"img-%d" % i, "image/png", url="u%d" % (i % 3))
        files = sorted(x.name for x in (d / "bg").glob("bg_*.png"))
        return files, len(p._bg_index), (d / "bg_index.json").exists()
    files11, idx11, has_idx = b11_keep()
    check("B11 只保留最近 bg_keep 张", len(files11) == 5, len(files11))
    check("B11 索引同步修剪", idx11 == 5, idx11)
    check("B11 索引落盘", has_idx, has_idx)
    import re as _re
    check("B11 文件名简洁（时间戳，无哈希）",
          all(_re.match(r"^bg_\d{8}_\d{6}(-\d+)?\.png$", n) for n in files11), files11)

    async def b11_lookup():
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="ts_b11l_"))
        p = make_plugin(); p._data_dir = d; p.bg_keep = 20
        p._save_bg_data(b"AAA", "image/png", url="https://x/a.png")
        p._save_bg_data(b"BBB", "image/png", url="https://x/b.png")
        p._bg_mark_served("https://x/a.png")
        r = await p.api_bg_file(FakeReq(u="https://x/a.png"))
        return p._bg_entry_for("https://x/a.png"), r
    entry11, resp11 = asyncio.run(b11_lookup())
    check("B11 按 URL 反查到对应那张", entry11 and entry11.get("url") == "https://x/a.png", entry11)
    check("B11 下载返回该 URL 的字节（不是最新那张）",
          getattr(resp11, "body", b"") == b"AAA", getattr(resp11, "body", b""))

    # ── B12 同一图源 URL 多张时，下载要精确到"眼前这张"（t= 令牌）──
    async def b12():
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="ts_b12_"))
        p = make_plugin(); p._data_dir = d; p.bg_keep = 20
        async def fake_pick(**kw): return "https://x.example/acg"
        p._bg_pick = fake_pick
        seq = [b"FIRST", b"SECOND"]
        calls = {"n": 0}
        async def fake_dl(url):
            v = seq[min(calls["n"], 1)]; calls["n"] += 1
            return v, "image/png"
        p._download_bg = fake_dl
        await p.api_bg_random(FakeReq(t="111"))
        await p.api_bg_random(FakeReq(t="222"))
        r1 = await p.api_bg_file(FakeReq(t="111"))
        r2 = await p.api_bg_file(FakeReq(t="222"))
        return getattr(r1, "body", b""), getattr(r2, "body", b"")
    b12a, b12b = asyncio.run(b12())
    check("B12 令牌 111 取回第一张", b12a == b"FIRST", b12a)
    check("B12 令牌 222 取回第二张", b12b == b"SECOND", b12b)

    async def b12f():
        p = make_plugin()
        r = await p.api_bg_file(FakeReq(f="../etc/passwd"))
        return resp_status(r)
    check("B12 非法文件名被拒绝", asyncio.run(b12f()) == 400)

    # ── B13 meta 模式：返回公开 key 图片 URL，<img> 无需鉴权也能加载 ──
    async def b13():
        import tempfile
        d = Path(tempfile.mkdtemp(prefix="ts_b13_"))
        p = make_plugin(); p._data_dir = d; p.bg_keep = 20
        async def fake_pick(**kw): return "https://x.example/acg"
        p._bg_pick = fake_pick
        async def fake_dl(url): return b"METAIMG", "image/png"
        p._download_bg = fake_dl
        j = await p.api_bg_random(FakeReq(meta="1", t="tok13"))
        url = j.get("url", "")
        key = url.split("k=")[-1] if "k=" in url else ""
        r = await p.api_bg_img(FakeReq(k=key))
        r0 = await p.api_bg_img(FakeReq(k="bad"))
        return j, getattr(r, "body", b""), resp_status(r0)
    j13, body13, bad13 = asyncio.run(b13())
    check("B13 meta 返回公开 URL", j13.get("url", "").startswith("/api/plugin/") and "k=" in j13.get("url", ""), j13)
    check("B13 meta 带库文件名", bool(j13.get("file")), j13)
    check("B13 公开端点按 key 返回同一份字节", body13 == b"METAIMG", body13)
    check("B13 错误 key 返回 404", bad13 == 404, bad13)

    ok = all(RESULTS)
    print(f"\nTOTAL {sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
