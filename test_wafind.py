#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""蛙找自测：建 demo 索引，验证典型自然语言搜索的排序。"""
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_demo
from wafind_core import (DEFAULT_CONFIG, BackgroundIndexer, Index, Searcher,
                         clear_search_history, detect_everything,
                         extract_options_from_config, load_config,
                         load_state, record_recent_open, record_search,
                         save_config)

CASES = [
    ("上个月海岸的图片", "欧洲北部海岸悬崖.png"),
    ("海岸的图片", "欧洲北部海岸悬崖.png"),
    ("讲额度的文档", "Muse额度使用记录.md"),
    ("音乐小组件的说明", "windows-music-widget-说明.txt"),
    ("昨天的表格", "本月账单.csv"),
    ("额度条的代码", "quota_bar.py"),
]


def main():
    make_demo.main()
    with tempfile.TemporaryDirectory() as tmp:
        idx = Index(db_path=os.path.join(tmp, "test.db"))
        stats = idx.index_folder(make_demo.DEMO)
        print(f"\n索引：共 {stats['total']} 个文件，更新 {stats['updated']}")
        # 增量：再索引一次应全部跳过
        stats2 = idx.index_folder(make_demo.DEMO)
        print(f"增量复扫：更新 {stats2['updated']}，"
              f"跳过 {stats2['skipped_unchanged']}")
        assert stats2["updated"] == 0, "增量索引未生效"

        searcher = Searcher(idx.all_files())
        passed = 0
        for query, expect_first in CASES:
            results, q = searcher.search(query)
            first = results[0]["name"] if results else "(无结果)"
            ok = first == expect_first
            passed += ok
            print(f"\n{'✅' if ok else '❌'} 搜「{query}」"
                  f" 期望第一：{expect_first}，实际：{first}")
            for r in results[:3]:
                print(f"   [{r['relevance']:3d}%] {r['name']} — {r['snippet']}")
        print(f"\n结果：{passed}/{len(CASES)} 通过")
        ok_all = passed == len(CASES)

        # ---- v0.3.0 预索引 / 增量监听自测 ----
        # 配置保存/恢复（多文件夹）
        cfg_file = os.path.join(tmp, "config.json")
        save_config({"folders": [make_demo.DEMO], "poll_interval": 30,
                     "watch_enabled": True, "everything_enabled": False},
                    path=cfg_file)
        cfg = load_config(path=cfg_file)
        assert cfg["folders"] == [make_demo.DEMO], "配置恢复失败"
        print("✅ 配置保存/恢复（预索引目录多选）")

        # 后台预索引：启动后自动读盘，搜索不等它
        work = os.path.join(tmp, "work")
        shutil.copytree(make_demo.DEMO, work)
        idx2 = Index(db_path=os.path.join(tmp, "pre.db"))
        statuses = []
        indexer = BackgroundIndexer(idx2, [work], poll_interval=5,
                                    on_status=statuses.append)
        indexer.start()
        deadline = time.time() + 15
        while time.time() < deadline and idx2.count() < 7:
            time.sleep(0.1)
        assert idx2.count() == 7, f"预索引未完成：{idx2.count()}"
        assert any(st["phase"] == "preindex" for st in statuses)
        print(f"✅ 后台预索引完成：已索引 {idx2.count()} 个文件，"
              f"上次更新 {idx2.last_update() is not None}")

        # 增量监听：改一个文件后轮询能更新索引并搜到新内容
        target = os.path.join(work, "会议纪要-产品评审.md")
        with open(target, "a", encoding="utf-8") as f:
            f.write("\n补充：蛙小满预读盘验收通过，紫薯布丁暗号。\n")
        os.utime(target, (time.time() + 2, time.time() + 2))
        stats = indexer.poll_once()
        assert stats["changed"] and stats["updated"] >= 1, stats
        results, _ = Searcher(idx2.all_files()).search("紫薯布丁暗号")
        assert results and results[0]["name"] == "会议纪要-产品评审.md", \
            [r["name"] for r in results]
        print(f"✅ 增量轮询更新：updated={stats['updated']}，"
              "新内容可搜到并排第一")
        # 无变化时轮询不重读
        stats2 = indexer.poll_once()
        assert stats2["updated"] == 0, stats2
        print("✅ 无变化轮询不重读内容")
        indexer.stop()

        # Everything 可选插件探测（没装也不报错）
        info = detect_everything()
        assert "found" in info and "hint" in info
        print(f"✅ Everything 探测：{info['hint']}")

        # ---- v0.5.0 自定义设置自测 ----
        # 旧配置兼容迁移：只有 v0.3 的 4 个键，新键补默认
        old_file = os.path.join(tmp, "old_config.json")
        with open(old_file, "w", encoding="utf-8") as f:
            f.write('{"folders": ["/tmp/x"], "poll_interval": 45,'
                    ' "watch_enabled": false, "everything_enabled": true}')
        cfg = load_config(path=old_file)
        assert cfg["folders"] == ["/tmp/x"] and cfg["watch_enabled"] is False
        assert cfg["theme"] == DEFAULT_CONFIG["theme"]
        assert cfg["poll_interval"] in (10, 30, 60, 300), cfg["poll_interval"]
        assert set(cfg) == set(DEFAULT_CONFIG)
        print("✅ 旧配置迁移：缺键补默认、非标准轮询间隔就近吸附")

        # 非法取值校验回退
        bad = dict(DEFAULT_CONFIG, theme="rainbow", accent="pink",
                   debounce_ms=99999, min_relevance=-5, result_limit=7,
                   font_size="huge", focus_shortcut="F13")
        save_config(bad, path=cfg_file)
        cfg = load_config(path=cfg_file)
        assert cfg["theme"] == "dark" and cfg["accent"] == "yellow"
        assert cfg["debounce_ms"] == 1000 and cfg["min_relevance"] == 0
        assert cfg["result_limit"] == 10 and cfg["font_size"] == "medium"
        assert cfg["focus_shortcut"] == "Ctrl+K"
        print("✅ 设置校验：非法枚举/越界数值回退或钳制")

        # 全部设置保存/恢复往返
        custom = dict(DEFAULT_CONFIG, theme="light", accent="sky",
                      font_size="large", card_density="compact",
                      show_snippet=False, result_limit=50, debounce_ms=0,
                      min_relevance=30, default_category="image",
                      auto_preindex=False, max_file_mb=5,
                      ignore_dirs="node_modules,secret_dir",
                      ignore_exts=".tmp,.log,.bak",
                      focus_shortcut="Alt+Space", poll_interval=300)
        save_config(custom, path=cfg_file)
        assert load_config(path=cfg_file) == custom
        print("✅ 设置保存/恢复往返一致")

        # 忽略规则 + 单文件体积上限
        tree = os.path.join(tmp, "tree")
        os.makedirs(os.path.join(tree, "secret_dir"))
        os.makedirs(os.path.join(tree, "normal"))
        with open(os.path.join(tree, "normal", "公开文档.md"), "w",
                  encoding="utf-8") as f:
            f.write("紫薯布丁公开暗号")
        with open(os.path.join(tree, "secret_dir", "秘密文档.md"), "w",
                  encoding="utf-8") as f:
            f.write("紫薯布丁秘密暗号")
        with open(os.path.join(tree, "normal", "调试日志.log"), "w",
                  encoding="utf-8") as f:
            f.write("紫薯布丁日志暗号")
        with open(os.path.join(tree, "normal", "大文件文档.md"), "w",
                  encoding="utf-8") as f:
            f.write("紫薯布丁大文件暗号" + "填" * 5000)
        idx3 = Index(db_path=os.path.join(tmp, "ignore.db"))
        idx3.index_folder(tree, ignore_dirs="secret_dir",
                          ignore_exts=".log", max_file_bytes=1024)
        names = {f["name"] for f in idx3.all_files()}
        assert "公开文档.md" in names and "大文件文档.md" in names, names
        assert "秘密文档.md" not in names, "忽略文件夹未生效"
        assert "调试日志.log" not in names, "忽略扩展名未生效"
        big = [f for f in idx3.all_files()
               if f["name"] == "大文件文档.md"][0]
        assert big["content"] == "" and "只索引文件名" in big["meta"]["note"]
        print("✅ 忽略规则生效；超限大文件只索引文件名不读正文")
        # 改忽略规则重扫：新忽略的文件从索引移除
        idx3.index_folder(tree, ignore_dirs="secret_dir,normal",
                          ignore_exts=".log")
        assert idx3.count() == 0, idx3.count()
        print("✅ 忽略规则变更重扫后旧索引被移除")

        # 搜索设置：相关度阈值 + 默认类型过滤
        results, _ = searcher.search("海岸的图片", min_relevance=50)
        assert results and all(r["relevance"] >= 50 for r in results)
        assert results[0]["name"] == "欧洲北部海岸悬崖.png"
        results, _ = searcher.search("额度", category_filter="sheet")
        assert all(r["category"] == "sheet" for r in results), results
        print("✅ 相关度阈值与默认类型过滤生效")

        # 清除索引缓存
        removed = idx3.clear()
        assert idx3.count() == 0 and idx3.last_update() is None
        print(f"✅ 清除索引缓存：removed={removed}")

        # ---- v0.6.0 搜索内容设置自测 ----
        now = time.time()

        def mk(name, content="", cat="doc", mtime=None, size=100,
               path=None):
            return {"path": path or ("/x/" + name), "name": name,
                    "category": cat, "size": size,
                    "mtime": mtime or now, "content": content, "meta": {}}

        # 同义词：正文只有「资料」，搜「文档」靠同义词扩展命中；
        # 关掉同义词（且关类型意图避免干扰）则搜不到
        syn_files = [mk("记录.txt", "资料整理完毕，请查收"),
                     mk("天气.txt", "今天晴朗适合出行")]
        r, _ = Searcher(syn_files, {"type_intent_enabled": False}).search(
            "文档")
        assert r and r[0]["name"] == "记录.txt", [x["name"] for x in r]
        r, _ = Searcher(syn_files, {"type_intent_enabled": False,
                                    "synonyms_enabled": False}).search(
            "文档")
        assert not r, [x["name"] for x in r]
        # 搜「照片」找到图片文件（同义词+类型意图）
        r, _ = searcher.search("照片")
        assert r and r[0]["category"] == "image", [x["name"] for x in r]
        print("✅ 同义词扩展：搜「文档」命中正文「资料」、搜「照片」命中图片；"
              "关掉后不命中")

        # 拼音：首字母 oz / 全拼 ouzhou 找到中文名文件；关掉搜不到
        for query in ("oz", "ouzhou", "ozbb"):
            r, _ = searcher.search(query)
            assert r and r[0]["name"] == "欧洲北部海岸悬崖.png", \
                (query, [x["name"] for x in r])
        r, _ = Searcher(idx.all_files(),
                        {"pinyin_enabled": False}).search("ouzhou")
        assert not r
        print("✅ 拼音搜索：oz/ouzhou/ozbb 均命中「欧洲北部海岸悬崖.png」；"
              "关掉后不命中")

        # 模糊：把「海岸」打成「海安」，模糊开时目标排第一，
        # 关掉时只靠单字「海」命中的海边文件排第一
        fuzzy_files = [mk("海岸风光.txt", "海岸线很长"),
                       mk("日记.txt", "海 海 海 海 海 海 海 海")]
        r, _ = Searcher(fuzzy_files).search("海安")
        assert r and r[0]["name"] == "海岸风光.txt", [x["name"] for x in r]
        r, _ = Searcher(fuzzy_files, {"fuzzy_enabled": False}).search("海安")
        assert r and r[0]["name"] == "日记.txt", [x["name"] for x in r]
        print("✅ 模糊匹配：打错「海安」仍把「海岸风光」排第一；关掉后不纠错")

        # 字段权重滑杆改变排序
        weight_files = [mk("额度.txt", ""), mk("记录.txt", "额度 " * 3)]
        r, _ = Searcher(weight_files, {"name_weight": 10,
                                       "body_weight": 1}).search("额度")
        assert r[0]["name"] == "额度.txt", [x["name"] for x in r]
        r, _ = Searcher(weight_files, {"name_weight": 1,
                                       "body_weight": 5}).search("额度")
        assert r[0]["name"] == "记录.txt", [x["name"] for x in r]
        print("✅ 文件名/正文权重滑杆真实改变排序")

        # 新文件加权 / 意图开关 / 精确短语
        recent_files = [mk("报告旧.txt", "季度报告", mtime=now - 200 * 86400),
                        mk("报告新.txt", "季度报告", mtime=now)]
        r, _ = Searcher(recent_files,
                        {"recent_boost_enabled": True}).search("季度报告")
        assert r[0]["name"] == "报告新.txt", [x["name"] for x in r]
        r, q = Searcher(syn_files, {"time_intent_enabled": False,
                                    "type_intent_enabled": False}).search(
            "上个月的图片")
        assert q["time"] is None and q["category"] is None, q
        phrase_files = [mk("甲.txt", "紫薯布丁和暗号分开出现"),
                        mk("乙.txt", "暗号是紫薯布丁暗号请记好")]
        r, _ = Searcher(phrase_files).search("「紫薯布丁暗号」")
        assert r and r[0]["name"] == "乙.txt", [x["name"] for x in r]
        print("✅ 新文件加权、时间/类型意图开关、精确短语置顶生效")

        # 摘要长度 + 重复提示
        long_files = [mk("长文.txt", "额度" + "填" * 300)]
        r, _ = Searcher(long_files, {"snippet_length": "short"}).search(
            "额度")
        short_len = len(r[0]["snippet"])
        r, _ = Searcher(long_files, {"snippet_length": "long"}).search(
            "额度")
        assert len(r[0]["snippet"]) > short_len, \
            (short_len, len(r[0]["snippet"]))
        dup_files = [mk("报告.md", "报告内容", path="/a/报告.md"),
                     mk("报告.md", "报告内容", path="/b/报告.md"),
                     mk("其他.md", "报告内容", size=999, path="/c/其他.md")]
        r, _ = Searcher(dup_files).search("报告")
        dup = {x["path"]: x.get("duplicate") for x in r}
        assert dup["/a/报告.md"] and dup["/b/报告.md"], dup
        assert not dup["/c/其他.md"], dup
        r, _ = Searcher(dup_files,
                        {"duplicate_hint_enabled": False}).search("报告")
        assert all("duplicate" not in x for x in r)
        print("✅ 摘要长度可调；同名同大小标疑似重复，关掉后不标")

        # ---- v0.6.0 索引内容设置自测 ----
        content_tree = os.path.join(tmp, "content_tree")
        os.makedirs(content_tree)
        with open(os.path.join(content_tree, "正文文档.md"), "w",
                  encoding="utf-8") as f:
            f.write("紫薯布丁暗号")
        with open(os.path.join(content_tree, "脚本.py"), "w",
                  encoding="utf-8") as f:
            f.write("# 蓝莓蛋糕代码暗号\nprint('hi')\n")
        with open(os.path.join(content_tree, ".隐藏文档.md"), "w",
                  encoding="utf-8") as f:
            f.write("草莓牛奶隐藏暗号")
        idx4 = Index(db_path=os.path.join(tmp, "content.db"))
        idx4.index_folder(content_tree,
                          extract_options=extract_options_from_config(
                              DEFAULT_CONFIG))
        names = {f["name"] for f in idx4.all_files()}
        assert ".隐藏文档.md" not in names, names  # 默认不索引隐藏
        r, _ = Searcher(idx4.all_files()).search("紫薯布丁")
        assert r and r[0]["name"] == "正文文档.md"
        # 关正文提取后重扫：正文词搜不到（指纹变化强制重读）
        off_cfg = dict(DEFAULT_CONFIG, extract_text=False,
                       extract_code=False)
        idx4.index_folder(content_tree,
                          extract_options=extract_options_from_config(
                              off_cfg))
        assert all(f["content"] == "" for f in idx4.all_files()), \
            [(f["name"], f["content"][:10]) for f in idx4.all_files()]
        r, _ = Searcher(idx4.all_files()).search("紫薯布丁")
        assert not r, [x["name"] for x in r]
        # 打开隐藏文件索引后重扫：隐藏文件进索引
        hidden_cfg = dict(DEFAULT_CONFIG, index_hidden=True)
        idx4.index_folder(content_tree,
                          extract_options=extract_options_from_config(
                              hidden_cfg))
        names = {f["name"] for f in idx4.all_files()}
        assert ".隐藏文档.md" in names, names
        print("✅ 正文提取分组开关（关后正文搜不到）、隐藏文件开关生效")

        # 图片元数据开关
        img_idx = Index(db_path=os.path.join(tmp, "img.db"))
        img_idx.index_folder(make_demo.DEMO, extract_options=dict(
            extract_options_from_config(DEFAULT_CONFIG), image_meta=False))
        coast = [f for f in img_idx.all_files()
                 if f["name"] == "欧洲北部海岸悬崖.png"][0]
        assert "width" not in coast["meta"], coast["meta"]
        img_idx.index_folder(make_demo.DEMO,
                             extract_options=extract_options_from_config(
                                 DEFAULT_CONFIG))
        coast = [f for f in img_idx.all_files()
                 if f["name"] == "欧洲北部海岸悬崖.png"][0]
        assert coast["meta"].get("width") == 1920, coast["meta"]
        print("✅ 图片元数据开关：关后无尺寸、开后恢复 1920 宽")

        # ---- v0.6.0 结果与行为：历史/最近打开/配置往返 ----
        state_file = os.path.join(tmp, "state.json")
        record_search("海岸的图片", limit=2, path=state_file)
        record_search("额度的文档", limit=2, path=state_file)
        history = record_search("海岸的图片", limit=2, path=state_file)
        assert history == ["海岸的图片", "额度的文档"], history
        history = record_search("第三条", limit=2, path=state_file)
        assert history == ["第三条", "海岸的图片"], history  # 上限截断
        assert clear_search_history(path=state_file) == []
        assert load_state(path=state_file)["search_history"] == []
        record_recent_open("/a/报告.md", path=state_file)
        recent = record_recent_open("/b/报告.md", path=state_file)
        recent = record_recent_open("/a/报告.md", path=state_file)
        assert recent == ["/a/报告.md", "/b/报告.md"], recent
        print("✅ 搜索历史保存/去重/上限/清除、最近打开记录生效")

        # v0.6 新设置保存/恢复往返 + 非法值校验
        custom6 = dict(DEFAULT_CONFIG, synonyms_enabled=False,
                       pinyin_enabled=False, fuzzy_enabled=False,
                       name_weight=9, body_weight=4,
                       recent_boost_enabled=True,
                       time_intent_enabled=False,
                       type_intent_enabled=False,
                       exact_phrase_enabled=False, extract_docs=False,
                       extract_pdf=False, extract_code=False,
                       extract_text=False, image_meta=False,
                       snippet_length="long", snippet_lines=4,
                       index_hidden=True, follow_symlinks=True,
                       double_click_action="copy_path",
                       confirm_before_open=True,
                       search_history_enabled=False,
                       search_history_limit=50,
                       recent_open_enabled=False,
                       duplicate_hint_enabled=False)
        save_config(custom6, path=cfg_file)
        assert load_config(path=cfg_file) == custom6
        bad6 = dict(DEFAULT_CONFIG, snippet_length="huge",
                    double_click_action="explode", name_weight=99,
                    body_weight=0, snippet_lines=9,
                    search_history_limit=7)
        save_config(bad6, path=cfg_file)
        cfg = load_config(path=cfg_file)
        assert cfg["snippet_length"] == "medium"
        assert cfg["double_click_action"] == "open_file"
        assert cfg["name_weight"] == 10 and cfg["body_weight"] == 1
        assert cfg["snippet_lines"] == 4
        assert cfg["search_history_limit"] == 10
        # v0.5 旧配置（无 v0.6 键）迁移补默认
        assert set(cfg) == set(DEFAULT_CONFIG)
        print("✅ v0.6 设置保存/恢复往返、非法值校验、旧配置迁移")
        print(f"\n全部自测通过（典型搜索 {passed}/{len(CASES)} + "
              "v0.3 预索引 + v0.5 设置 + v0.6 内容设置）")
        return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
