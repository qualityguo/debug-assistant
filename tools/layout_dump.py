#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Qt 布局透视镜:导出运行中窗口的完整布局参数为单个 JSON(截图内嵌),供 layout_view.html 查看

用法:
  # 输入工程目录,自动发现入口,导出所有内置界面状态(推荐)
  ../.venv/bin/python tools/layout_dump.py . -o layout.json

  # 追加自定义状态页
  ../.venv/bin/python tools/layout_dump.py . -o layout.json \
      --add-state '自动换行=win.wrap_check.setChecked(True)'

  # 手动指定入口(自动发现失败时)
  ../.venv/bin/python tools/layout_dump.py . --target debug_assistant.main_window:DebugAssistant

  # 只导单个状态,导出前执行脚本切换
  ../.venv/bin/python tools/layout_dump.py . --exec "win.conn_type_combo.setCurrentIndex(2)"

输出单个 JSON 文件:控件树 + 布局参数 + 各状态截图(base64 内嵌),HTML 打开即用
"""

import argparse
import base64
import importlib
import json
import os
import re
import sys
import time

from PyQt6.QtCore import QBuffer, QTimer
from PyQt6.QtWidgets import QApplication, QGridLayout, QLayout, QWidget


def discover_target(project_dir: str) -> str:
    """自动发现工程的 Qt 主窗口入口,返回 "模块:类名"

    发现顺序:
    1. run.sh 里的 `python -m 模块` + 该模块 import 的 QMainWindow 子类
    2. 工程内含 QMainWindow 子类的 .py(优先 main_window.py / app.py / main.py)
    """
    cand_dirs = [project_dir]

    def iter_py_files():
        for d in cand_dirs:
            for root, dirs, files in os.walk(d):
                dirs[:] = [x for x in dirs if not x.startswith(".") and x != "tools"]
                for f in files:
                    if f.endswith(".py"):
                        yield os.path.join(root, f)

    # 1) run.sh 的 -m 模块
    run_sh = os.path.join(project_dir, "run.sh")
    entry_mod = None
    if os.path.exists(run_sh):
        m = re.search(r"-m\s+([\w.]+)", open(run_sh, encoding="utf-8").read())
        if m:
            entry_mod = m.group(1)

    class_re = re.compile(r"class\s+(\w+)\s*\(\s*(?:\w+\.)?(QMainWindow)\s*\)")
    found = []  # (优先级, 模块, 类名)
    for path in iter_py_files():
        try:
            src = open(path, encoding="utf-8").read()
        except OSError:
            continue
        m = class_re.search(src)
        if not m:
            continue
        rel = os.path.relpath(path, project_dir)
        mod = rel[:-3].replace(os.sep, ".")
        for part in mod.split("."):
            if part == part.upper():  # 跳过 tests 下的纯大写目录等情况
                continue
        prio = 0
        base = os.path.basename(path)
        if entry_mod and (mod == entry_mod or mod.endswith("." + entry_mod.split(".")[-1])):
            prio = -1
        elif base in ("main_window.py", "app.py", "main.py"):
            prio = 1
        elif rel.startswith("tests"):
            prio = 5
        found.append((prio, mod, m.group(1)))
    if not found:
        raise SystemExit(f"未在 {project_dir} 中发现 QMainWindow 子类,请用 --target 模块:类名 指定")
    found.sort()
    _, mod, cls = found[0]
    return f"{mod}:{cls}"


def _font_info(w) -> dict:
    f = w.font()
    return {"family": f.family(), "px": f.pixelSize() or f.pointSize(),
            "weight": f.weight(), "bold": f.bold()}


def _layout_item_info(layout: QLayout) -> dict:
    """布局自身的参数:类型/间距/边距/stretch"""
    m = layout.contentsMargins()
    info = {"type": type(layout).__name__,
            "spacing": layout.spacing(),
            "margins": [m.left(), m.top(), m.right(), m.bottom()]}
    if isinstance(layout, QGridLayout):
        info["rowStretch"] = [layout.rowStretch(i) for i in range(layout.rowCount())]
        info["colStretch"] = [layout.columnStretch(i) for i in range(layout.columnCount())]
    return info


def _widget_text(w: QWidget) -> str:
    for attr in ("text", "placeholderText"):
        try:
            t = getattr(w, attr)()
            if t:
                return t
        except Exception:
            pass
    return ""


def dump_widget(w: QWidget, win: QWidget, out: list, grid_cells: dict) -> None:
    """递归导出控件;grid_cells 由 build_grid_index 填充:widget -> (row,col,rs,cs,align)"""
    # 严格用 isVisible():isVisibleTo 不检查祖先是否隐藏,会把隐藏面板的子控件
    # 误标为可见,而从未显示过的控件保留 Qt 默认几何 640×480,产生误导性色块
    vis = w.isVisible()
    laid_out = vis or (w.width(), w.height()) != (640, 480) or w is win
    pos = w.mapTo(win, w.rect().topLeft()) if laid_out else None
    rec = {
        "cls": type(w).__name__,
        "name": w.objectName() or "",
        "text": _widget_text(w),
        "visible": vis,
        # 从未参与布局的控件几何是垃圾值(默认 640×480),标记 laid=false 供查看器降级显示
        "laid": laid_out,
        "x": pos.x() if pos else 0, "y": pos.y() if pos else 0,
        "w": w.width() if laid_out else 0, "h": w.height() if laid_out else 0,
        "hint": [w.sizeHint().width(), w.sizeHint().height()],
        "min": [w.minimumWidth(), w.minimumHeight()],
        "max": [w.maximumWidth(), w.maximumHeight()],
        "fixed": w.minimumWidth() == w.maximumWidth() and w.minimumHeight() == w.maximumHeight(),
        "font": _font_info(w),
    }
    cell = grid_cells.get(w)
    if cell:
        rec["grid"] = cell  # [row, col, rowSpan, colSpan, alignment]
    lay = w.layout()
    if lay is not None:
        rec["layout"] = _layout_item_info(lay)
        build_grid_index(lay, grid_cells)
    sp = w.sizePolicy()
    rec["sizePolicy"] = f"{sp.horizontalPolicy().name[0:4]}/{sp.verticalPolicy().name[0:4]}"
    out.append(rec)
    # 遍历直接子控件(含布局管理的和直接挂载的,QMainWindow 的中央控件不走 layout())
    for child in w.children():
        if isinstance(child, QWidget) and not child.isWindow():
            dump_widget(child, win, out, grid_cells)


def build_grid_index(layout: QLayout, cells: dict) -> None:
    """记录 QGridLayout 中每个子控件所在的行列/span/对齐"""
    if not isinstance(layout, QGridLayout):
        return
    for i in range(layout.count()):
        item = layout.itemAt(i)
        w = item.widget()
        if w is None:
            continue
        row, col, rs, cs = layout.getItemPosition(i)
        cells[w] = [row, col, rs, cs]


def grab_b64(win) -> str:
    """窗口截图转 base64(内嵌 JSON,查看器单文件即可用)"""
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    win.grab().save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(bytes(buf.data())).decode()


def suppress_dialogs() -> None:
    """状态枚举期间屏蔽模态弹窗,防止"记录/文件数据源"等勾选触发对话框后死等

    弹窗被当作取消处理:取消类勾选会自动弹回,布局取样不受影响
    """
    from PyQt6.QtWidgets import QFileDialog, QMessageBox

    for name in ("critical", "information", "warning", "about", "question"):
        setattr(QMessageBox, name, staticmethod(lambda *a, **k: None))
    QMessageBox.exec = lambda self, *a, **k: 0  # 实例式模态弹窗
    for name in ("getOpenFileName", "getSaveFileName", "getExistingDirectory"):
        setattr(QFileDialog, name, staticmethod(lambda *a, **k: ("", "")))


def main() -> None:
    ap = argparse.ArgumentParser(description="Qt 布局透视镜 dump 工具",
                                 epilog="示例: python tools/layout_dump.py . -o layout.json --states")
    ap.add_argument("project", nargs="?", default=".",
                    help="工程目录(自动发现 Qt 主窗口入口)")
    ap.add_argument("-o", "--output", default="layout.json", help="输出 JSON 文件(单文件,含截图)")
    ap.add_argument("--target", default="",
                    help="手动指定入口 模块:类名(自动发现失败时)")
    ap.add_argument("--exec", dest="script", default="",
                    help="单状态模式:dump 前执行的 Python 片段,变量 win 可用")
    ap.add_argument("--states", action="store_true", default=True,
                    help="导出全部内置界面状态(默认行为,多页签)")
    ap.add_argument("--one", action="store_true",
                    help="只导出当前默认状态(配合 --exec)")
    ap.add_argument("--add-state", action="append", default=[], metavar="名称=脚本",
                    help="追加自定义状态,如 --add-state '自动换行=win.wrap_check.setChecked(True)'")
    ap.add_argument("--offscreen", action="store_true", help="离屏渲染,无需显示器")
    args = ap.parse_args()

    project = os.path.abspath(args.project)
    sys.path.insert(0, project)
    target = args.target or discover_target(project)
    print(f"入口: {target}")

    if args.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(sys.argv[:1])

    mod_name, cls_name = target.split(":")
    win_cls = getattr(importlib.import_module(mod_name), cls_name)

    def wait_layout(ms=120):
        """轮询事件循环等布局稳定。

        不能用 singleShot+app.exec():quit() 退出后窗口会被隐藏,
        之后采样的几何全是隐藏前的残留值(从未显示的控件则保留默认 640×480)
        """
        t0 = time.time()
        while time.time() - t0 < ms / 1000:
            app.processEvents()
            time.sleep(0.005)

    def new_window():
        """全新窗口实例,避免状态互相污染"""
        w = win_cls()
        w.show()
        wait_layout()
        return w

    def settle_and_dump(win):
        """等布局稳定后取样一个状态"""
        wait_layout()
        widgets: list = []
        grid_cells: dict = {}
        dump_widget(win, win, widgets, grid_cells)
        return widgets

    def auto_states(sample_win):
        """自动发现界面状态:每个下拉框的每个选项一页,每个复选/单选各勾/取消一页

        跳过选项多于 6 个的下拉框(如串口列表/波特率,换选项不影响布局,只产生噪音页)。
        返回 (states, defaults):
          states   = [(名称, [(控件, 属性, 值), ...])]
          defaults = [(控件, 属性, 默认值), ...]  每页开始前复位,状态互不污染
        """
        from PyQt6.QtWidgets import QCheckBox, QComboBox, QRadioButton

        states = [("默认", [])]
        defaults = []
        combos = [c for c in sample_win.findChildren(QComboBox)
                  if 1 < c.count() <= 6]
        for c in combos:
            defaults.append((c, "currentIndex", c.currentIndex()))
            tag = c.objectName() or c.currentText()
            for i in range(c.count()):
                if i != c.currentIndex():
                    states.append((f"{tag}:{c.itemText(i)}", [(c, "currentIndex", i)]))
        boxes = ([b for b in sample_win.findChildren(QCheckBox)] +
                 [r for r in sample_win.findChildren(QRadioButton)])
        for b in boxes:
            defaults.append((b, "checked", b.isChecked()))
            tag = b.objectName() or b.text()
            verb = "取消" if b.isChecked() else "勾选"
            states.append((f"{tag}:{verb}", [(b, "checked", not b.isChecked())]))
        return states[:40], defaults  # 页数封顶,防止噪音状态爆炸

    def apply_ops(ops):
        for obj, attr, val in ops:
            getattr(obj, "setCurrentIndex" if attr == "currentIndex"
                    else "setChecked")(val)

    if not args.one:
        # 多状态导出:默认自动发现全部界面状态;--add-state 可再追加
        # 单窗口 + 每页前复位默认值(重建窗口会丢失控件引用,导致状态应用失效)
        suppress_dialogs()  # 勾选类状态可能触发选文件弹窗,屏蔽防死等
        win = new_window()
        if args.add_state:
            states, defaults = [("默认", [])], []
        else:
            states, defaults = auto_states(win)
        states += [(s.split("=", 1)[0], None, s.split("=", 1)[1])
                   for s in args.add_state]

        pages = []
        for st in states:
            name, ops = st[0], st[1]
            script = st[2] if len(st) > 2 else None
            apply_ops(defaults)  # 复位到默认状态,页与页互不污染
            if ops:
                apply_ops(ops)
            elif script:
                exec(script, {"win": win, "app": app})
            wait_layout()  # 等布局稳定(不能 quit 事件循环,窗口会隐藏)
            pages.append({"name": name, "widgets": settle_and_dump(win),
                          "shot": grab_b64(win)})
            print(f"  状态[{name}] 控件 {len(pages[-1]['widgets'])} 个")

        data = {
            "window": {"title": win.windowTitle(), "w": win.width(), "h": win.height(),
                       "cls": type(win).__name__},
            "pages": pages,
        }
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        print(f"已导出 {len(pages)} 个状态 -> {args.output}(单文件,含截图)")
        return

    if args.script:
        exec(args.script, {"win": win, "app": app})
    wait_layout()

    widgets: list = []
    grid_cells: dict = {}
    dump_widget(win, win, widgets, grid_cells)

    data = {
        "window": {"title": win.windowTitle(), "w": win.width(), "h": win.height(),
                   "cls": type(win).__name__},
        "pages": [{"name": "默认", "widgets": widgets, "shot": grab_b64(win)}],
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    n_vis = sum(1 for x in widgets if x["visible"])
    print(f"已导出 {len(widgets)} 个控件(可见 {n_vis}) -> {args.output}(单文件,含截图)")


if __name__ == "__main__":
    main()
