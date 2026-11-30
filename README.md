# 调试助手 (debug-assistant)

基于 **PyQt6 + pyserial + paramiko** 的跨平台串口 / SSH 调试工具。

## 功能

- **多实例标签壳**:收发、终端都是可装载页面插件,点右上角蓝色加号弹出菜单选择插件并创建独立实例(每个标签一套独立的连接与收发区),标签可关闭、可拖动排序;关闭已连接的标签会先弹确认;重启自动恢复上次的标签;首次启动默认开「收发 + 终端」两个标签
- **串口配置**:端口自动扫描(启动时与点开下拉框时)、波特率、数据位、停止位、校验位、流控
- **接收**:十六进制显示、日志模式/时间戳前缀(默认开)、自动换行分帧、记录到文件、暂停显示、清空、保存、RX 计数
- **发送**:十六进制发送(容错 `AA BB` / `0xAA` / 单字符)、追加 `\r\n`、Ctrl+Enter 发送、自动发送、TX 计数
- **字符集**:接收框/发送框右键独立选择 ANSIC(GBK,默认) / UTF8,增量解码不怕分帧截断
- **网络调试**:TCP Client / TCP Server / UDP 三种模式收发(见功能设计文档)
- **终端页**:串口 / SSH 双模式交互终端——左侧连接栏(串口参数与收发页一致;SSH 为主机/端口/用户/密码,密码密文显示),右侧黑色终端为完整 ANSI 仿真(pyte:颜色/光标定位/清屏),键入逐键即时发送(Enter 发送、Ctrl+C 中断、Tab 补全、方向键调历史、Ctrl+V 粘贴);右上角「记录」把收到的输出整理成可读文本保存到文件(自动去除 ANSI 颜色/控制序列);SSH 记住主机/端口/用户,密码不落盘
- **稳定性**:后台线程收发不卡界面、串口拔出自动检测、关窗自动释放串口
- **主题**:启动时跟随系统深浅色模式——深色系统下整界面(卡片、空隙、标签、菜单、消息框、文件对话框)切换为统一的暗色配色,浅色保持原 Tabby 风格;`DEBUG_ASSISTANT_THEME=dark` / `light` 可强制指定(配色定义集中在 `debug_assistant/theme.py`)

## 目录结构

```
debug-assistant/
├── main.py                    # 启动入口
├── run.sh                     # 一键启动脚本
├── requirements.txt
├── debug_assistant/          # 主包
│   ├── __init__.py
│   ├── __main__.py            # 支持 python -m debug_assistant
│   ├── app.py                 # 应用入口 main()
│   ├── main_window.py         # 标签壳:可关闭标签 + 加号新建,管理插件实例
│   ├── plugins.py             # 页面插件注册表(收发插件在此注册)
│   ├── send_receive.py        # 收发页面插件(QWidget,可多实例)
│   ├── terminal.py            # 终端页面插件:串口/SSH 交互终端(pyte 终端仿真)
│   ├── net.py                 # TCP/UDP 网络连接管理
│   ├── worker.py              # 串口后台读线程
│   ├── hex_utils.py           # 十六进制解析/显示工具
│   └── mcp/                   # MCP 服务(无 Qt,AI agent 用,纯 GUI 模式)
│       ├── __main__.py        # python -m debug_assistant.mcp 入口
│       ├── server.py          # 13 个 MCP 工具(stdio transport),全部路由到 gui: 页面
│       ├── gui_client.py      # GUI 控制套接字客户端(gui: 页面路由)
│       ├── gui_autostart.py   # MCP 启动时自动拉起 GUI(OpenCode 启动即带界面)
│       └── board_info.py      # board_info.json 解析与凭据回退
└── tests/
    ├── test_debug_assistant.py  # GUI 单元测试 + 伪终端回环 + 多实例标签壳测试
    ├── test_mcp_core.py         # MCP 核心层:游标语义/pty 串口/TCP/UDP/board_info
    ├── test_mcp_server.py       # MCP 协议层:内存 Client 全工具冒烟
    └── test_gui_autostart.py    # GUI 自动拉起:开关/锁防并发/陈旧锁接管/就绪等待
```

## 运行

虚拟环境在工程上级目录 `~/qt/.venv`(PyQt6、pyserial 已装好):

```bash
# 方式一:一键脚本
~/qt/debug-assistant/run.sh

# 方式二:模块方式
cd ~/qt/debug-assistant && ../.venv/bin/python -m debug_assistant

# 方式三:入口文件
~/qt/.venv/bin/python ~/qt/debug-assistant/main.py
```

## 测试

```bash
~/qt/.venv/bin/python tests/test_debug_assistant.py   # GUI 全量
~/qt/.venv/bin/python tests/test_mcp_core.py          # MCP 核心层
~/qt/.venv/bin/python tests/test_mcp_server.py        # MCP 协议层
~/qt/.venv/bin/python tests/test_gui_autostart.py     # GUI 自动拉起
```

GUI 测试含 hex 解析单元 + 伪终端(pty)真实收发链路 + 多实例标签壳 + 终端页(逐键发送/ANSI 渲染/记录洗刷)。

## MCP 服务(供 AI agent 调试板子)

`debug_assistant/mcp/` 是**纯 GUI 模式**的 MCP 服务:AI 的每一个操作都反映到调试助手界面上,
人和 AI 共享同一份屏幕,不存在任何无头连接(GUI 未运行时操作直接报错,入口会自动把 GUI 拉起来)。
核心是**游标语义**——`recv`/`wait_for` 只消费新数据,历史输出绝不重复匹配。

### 工具一览(13 个)

| 工具 | 用途 |
|---|---|
| `transport_list` | 枚举界面页面(gui_pages)、串口设备、board_info.json 板子 |
| `transport_open` | 打开/切换界面页面的连接(等同按"打开连接"按钮),`kind` 仅支持 `'gui'` |
| `transport_close` / `transport_status` | 断开页面连接(等同按关闭按钮)/ 页面状态(含 conn_type 连接类型与 target) |
| `gui_new_page` | 新建标签页(等同人点加号选插件) |
| `gui_close_page` | 删除标签页(等同人点 ×,其余页面 gui: 序号前移) |
| `gui_restart` | 手动拉起/重启 GUI(掉线自愈被放弃后的兜底手段) |
| `send` | 发文本(支持 `\r\n\t\x41` 转义)或 HEX(`hex='03'` 即 Ctrl+C),界面发送框/终端键盘可见 |
| `recv` | 读页面新数据(文本 + HEX 双视图) |
| `wait_for` / `send_and_wait` | 等模式 / 发命令等执行完(支持 idle 停稳模式) |
| `screen` | 页面当前屏幕(终端页 pyte 仿真去 ANSI;收发页接收日志尾部) |
| `log_export` | 导出页面日志留档(收发页完整收发日志;终端页当前屏幕) |

### 注册(OpenCode)

`~/.config/opencode/opencode.jsonc`:

```jsonc
{
  "mcp": {
    "debug-assistant": {
      "type": "local",
      "command": ["/home/ghq/qt/.venv/bin/python", "-m", "debug_assistant.mcp"],
      "environment": { "PYTHONPATH": "/home/ghq/qt/debug-assistant" }
    }
  }
}
```

### 随 OpenCode 自动拉起 GUI

OpenCode 启动时会拉起上面的 MCP 服务进程;`server.main()` 入口处若发现 GUI 没在运行
(控制套接字不可连),会自动在后台把调试助手界面拉起来。这样"人机共享屏幕"开箱即用:
打开 OpenCode,AI 就能在 `gui:` 页面上与你共用同一份界面。

护栏:GUI 已在跑不重复拉起;无显示环境(SSH 远程)自动跳过;锁文件防多客户端并发,
陈旧锁自动接管;子进程脱离会话组,输出重定向进日志,绝不污染 MCP 的 stdio 通道。
运行期 watchdog 持续巡检:GUI 掉线自动重拉(连续 3 次失败放弃,`gui_restart` 可手动重试),
GUI 进程退出即被回收不留僵尸。
拉起结果记录在 `<日志目录>/gui-autostart.log`(默认 `/tmp/dbg-mcp/`)。

控制开关(配在 mcp 的 `environment` 里):

| 环境变量 | 说明 |
|---|---|
| `DBGMCP_AUTOSTART_GUI=0` | 关闭自动拉起(默认开启) |
| `DBGMCP_GUI_CMD="..."` | 自定义 GUI 启动命令(shlex 解析,默认当前解释器 `-m debug_assistant`) |

### 人机共享屏幕

调试助手 GUI 启动时会开一个本地控制套接字。AI 经 MCP 看到的不是抽象连接,而是**你界面上的真实页面**(`gui:` 前缀的 id):

- AI 的发送走界面原有路径:收发页会把指令**填进发送框再点发送**(输入框和 TX 日志都可见),终端页等同键盘输入;
- 发送的历史指令会在接收日志里留一行 TX 记录(与界面格式一致),人和 AI 看到同一份输出;
- AI 可以替你按"打开/关闭连接"按钮(`transport_open(kind="gui", page=..., device=...)`);
- GUI 没开时 AI 的操作直接报错(服务入口会自动拉起 GUI,稍等重试即可)——所有操作都必须经由界面发生。
- **多实例**:多个调试助手窗口按候选套接字路径依次占用(主路径 / `-2` / `-3` …),MCP 按序探测存活实例;关闭其中任一实例(哪怕持有主路径),MCP 仍能自动找到并控制其余存活的实例。

### 约定

- 沿用 scon 的 `board_info.json`(cwd 逐级向上查找):`transport_list` 列出板子与串口,供选择界面要打开的设备;
- `log_export` 导出的是界面页面的日志(收发页完整收发日志、终端页当前屏幕),落盘路径由调用方指定;
- `DBGMCP_LOG_DIR` 环境变量只影响 GUI 自动拉起日志(`gui-autostart.log`)的位置。

## 依赖

```
PyQt6>=6.12
pyserial>=3.5   # 串口收发 + MCP transport_list 枚举串口
paramiko>=3.4   # 终端页 SSH 模式
pyte>=0.8       # 终端页 ANSI 终端仿真
mcp>=2.3        # MCP 服务(debug_assistant/mcp),仅需官方 SDK,无 Qt 依赖
```

重建环境:`python3 -m venv ~/qt/.venv && ~/qt/.venv/bin/pip install -r requirements.txt`

## 串口权限

Linux 下若打开 `/dev/ttyUSB0` 报 Permission denied,把用户加入 dialout 组后重新登录:

```bash
sudo usermod -aG dialout $USER
```

## 布局透视镜(开发工具)

`tools/` 下提供 Qt 布局透视镜,用于准确查看每个控件渲染后的几何与布局参数:

```bash
# 导出当前界面(串口模式)
../.venv/bin/python tools/layout_dump.py -o layout_serial

# offscreen 导出 + 切换到 TCP Server 模式后取样(--exec 支持任意 win 上的操作)
../.venv/bin/python tools/layout_dump.py -o layout_server --offscreen \
    --exec "win.conn_type_combo.setCurrentIndex(2)"

# 对任意 Qt 程序
../.venv/bin/python tools/layout_dump.py --target 模块.名:窗口类 -o dump
```

然后用浏览器打开 `tools/layout_view.html`,载入导出的 `.json`(可同时载入 `.png`
截图叠加对比):1:1 还原每个控件的位置与大小,悬停/点击查看几何、sizeHint、
min/max、sizePolicy、字体、网格行列、布局 spacing/margins/stretch 等全部参数。
