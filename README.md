# 调试助手 (debug-assistant)

基于 **PyQt6 + pyserial** 的跨平台串口调试工具。

## 功能

- **多实例标签壳**:整个收发页面是一个可装载插件「收发」,点右上角蓝色加号即可创建任意多个独立实例(每个标签一套独立的连接/收发区/计数),标签可关闭、可拖动排序;关闭已连接的标签会先弹确认;重启自动恢复上次的标签
- **串口配置**:端口自动扫描(启动时与点开下拉框时)、波特率、数据位、停止位、校验位、流控
- **接收**:十六进制显示、时间戳(默认关)、自动换行分帧、记录到文件、暂停显示、清空、保存、RX 计数
- **发送**:十六进制发送(容错 `AA BB` / `0xAA` / 单字符)、追加 `\r\n`、Ctrl+Enter 发送、自动发送、TX 计数
- **字符集**:接收框/发送框右键独立选择 ANSIC(GBK,默认) / UTF8,增量解码不怕分帧截断
- **网络调试**:TCP Client / TCP Server / UDP 三种模式收发(见功能设计文档)
- **稳定性**:后台线程收发不卡界面、串口拔出自动检测、关窗自动释放串口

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
│   ├── net.py                 # TCP/UDP 网络连接管理
│   ├── worker.py              # 串口后台读线程
│   └── hex_utils.py           # 十六进制解析/显示工具
└── tests/
    └── test_debug_assistant.py   # 单元测试 + 伪终端回环 + 多实例标签壳测试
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
~/qt/.venv/bin/python tests/test_debug_assistant.py
```

包含 46 项测试:hex 解析/显示单元测试 + 伪终端(pty)真实的打开→接收→HEX 显示→发送→回读链路测试 + 多实例标签壳测试(新建/关闭确认/TCP 跨实例互发/重启恢复)。

## 依赖

```
PyQt6>=6.12
pyserial>=3.5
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
