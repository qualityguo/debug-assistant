# 串口助手 (serial-assistant)

基于 **PyQt6 + pyserial** 的跨平台串口调试工具。

## 功能

- **串口配置**:端口自动扫描(启动时与点开下拉框时)、波特率、数据位、停止位、校验位、流控
- **接收**:十六进制显示、时间戳(默认关)、自动换行分帧、记录到文件、暂停显示、清空、保存、RX 计数
- **发送**:十六进制发送(容错 `AA BB` / `0xAA` / 单字符)、追加 `\r\n`、Ctrl+Enter 发送、自动发送、TX 计数
- **字符集**:接收框/发送框右键独立选择 ANSIC(GBK,默认) / UTF8,增量解码不怕分帧截断
- **稳定性**:后台线程收发不卡界面、串口拔出自动检测、关窗自动释放串口

## 目录结构

```
serial-assistant/
├── main.py                    # 启动入口
├── run.sh                     # 一键启动脚本
├── requirements.txt
├── serial_assistant/          # 主包
│   ├── __init__.py
│   ├── __main__.py            # 支持 python -m serial_assistant
│   ├── app.py                 # 应用入口 main()
│   ├── main_window.py         # 主窗口 UI
│   ├── worker.py              # 串口后台读线程
│   └── hex_utils.py           # 十六进制解析/显示工具
└── tests/
    └── test_serial_assistant.py   # 单元测试 + 伪终端回环测试
```

## 运行

虚拟环境在工程上级目录 `~/qt/.venv`(PyQt6、pyserial 已装好):

```bash
# 方式一:一键脚本
~/qt/serial-assistant/run.sh

# 方式二:模块方式
cd ~/qt/serial-assistant && ../.venv/bin/python -m serial_assistant

# 方式三:入口文件
~/qt/.venv/bin/python ~/qt/serial-assistant/main.py
```

## 测试

```bash
~/qt/.venv/bin/python tests/test_serial_assistant.py
```

包含 15 项测试:hex 解析/显示单元测试 + 伪终端(pty)真实的打开→接收→HEX 显示→发送→回读链路测试。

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
