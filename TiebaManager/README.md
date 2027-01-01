# 贴吧管理器 Python 版

[TiebaManager](https://github.com/xfgryujk/TiebaManager) 的 Python 桌面重写版，使用 PySide6 构建原生桌面界面，保持原 C++/MFC 版本的界面流程、XML 配置格式与核心行为，用于百度贴吧吧务的自动扫描与违规处理。

版本号：`1.0.0`。本项目为 GPLv2+ 衍生物，遵循仓库根目录的 `LICENSE.txt`。

## 功能

- **贴吧确认与缓存**：验证吧名、吧务权限、登录状态、tbs；一小时内复用贴吧信息缓存，失效自动更新。
- **扫描**：按页或页码范围（如 `1`、`1-5`）扫描主题帖、帖子与楼中楼；支持多工作线程、仅扫描标题、自定义扫描间隔与页数、简短日志、自动保存日志、自动校验与自动扫描。
- **规则引擎**：违规规则、信任规则、信任主题、用户黑名单；支持关键词/正则（包含或全匹配、忽略大小写、取反）、等级、时间（绝对时间与时间段）、楼层、图片（头像/签名/网络图片与 PSNR/MSSIM/模板匹配等）、图片内容（OpenCV 模型）、未知条件原样保留并写回。
- **操作**：删帖（含楼主联动删除、取消联动删除、只删不封、标题/首楼删主题）、封号（时长、理由、触发次数、客户端接口）、拉黑/解黑/循环封禁校验、申诉（D2F "day to free" 检查）、黑名单用户复查。
- **确认队列**：命中需确认规则时弹出确认窗，列出内容、作者信息、规则说明与命中位置；支持只看帖、忽略主题/作者、加入黑名单、点击规则跳转设置等；带防误触锁定。
- **图片缓存与数据库**：下载并缓存头像/图片，SQLite（`tb.db`）记录图片信息，定期清理 30 天未使用的数据。
- **日志与状态**：主窗口实时 HTML 日志、状态栏、扫描线程状态列表、确认/操作队列计数、托盘图标、保存/自动保存日志。
- **界面主题**：支持白天/黑夜主题切换：在设置的“关于&更新”页选择（切换时实时预览，取消可恢复），主题记录在 `options.xml` 的 `<Theme>` 中。
- **设置与方案**：扫描、操作、进阶、违规/信任规则、忽略主题、黑名单、方案管理（导入/导出/切换）、账号管理（百度APP扫码登录/多账号/切换）、关于与更新、工具页（保存扫描缓存、删除图片缓存与图片数据库记录）。
- **贴吧浏览器**：浏览主题、帖子、楼中楼、用户信息、图片，支持加载/搜索主题、按规则或黑名单跳转设置；主题与帖子列表分页支持第一页/上一页/下一页/尾页、页码跳转并显示总页数；图片查看支持序号跳转、第一张/上一张/下一张/最后一张并显示总张数。
- **插件**：进程内 Python 插件 API，替代原版 C++ DLL 插件。
- **更新**：从 GitHub 仓库 `tomingqiao/TiebaManager` 的 Releases 检查更新，使用 `httpx` 下载更新包、`zipfile` 解压并自动备份替换文件，无需 `curl.exe`/`7za.exe`；支持启动静默检查、后台自动检查、手动检查与重启生效。

## 运行环境

- Python 3.10+（开发与测试使用 Python 3.14）
- 依赖见 `requirements.txt` / `pyproject.toml`：
  - `PySide6>=6.6`：桌面 GUI
  - `aiotieba>=4.9.0`：贴吧协议层（封装在 `TiebaApi` 中）
  - `opencv-contrib-python`、`numpy`、`pillow`：图片处理与图片内容识别
  - `lxml`：XML 读写（保持与 C++ 版配置文件兼容）
  - `httpx`：更新检查与下载
  - `qasync`：Qt 与 asyncio 事件循环整合
  - `protobuf`：aiotieba 依赖
- 图片内容规则需要模型文件（`detect.caffemodel`、`detect.prototxt`、`sr.caffemodel`、`sr.prototxt`）。启动时会把 `Update/Model/` 下的模型移动到 `Model/`。

## 安装

```powershell
cd TiebaManager
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
# 可选：以可编辑包安装，获得 tieba-manager 命令行入口
pip install -e .
```

## 运行

```powershell
# 方式一：直接运行
python run.py

# 方式二：作为模块运行
python -m tieba_manager

# 方式三：已执行 pip install -e . 后
tieba-manager
```

命令行参数：

```text
--version          显示版本号并退出
--data-dir <目录>  指定数据目录（默认见下方“数据目录”）
```

也可以设置环境变量 `TIEBA_MANAGER_DATA` 指定默认数据目录（优先级高于程序默认目录，低于 `--data-dir`）。

## 数据目录

默认数据目录为**程序目录**：普通源码运行时是 `TiebaManager/`；使用 PyInstaller/Nuitka 打包后是可执行文件所在目录。目录结构与原 C++ 版保持一致，便于直接迁移：

```text
<data>/
├─ options.xml                  全局设置（当前账号、扫描页、主题、论坛缓存、自动更新等）
├─ Option/<方案名>.xml           扫描方案（规则、操作开关、黑名单等）
├─ User/<账号>/options.xml       账号级设置（当前方案、贴吧名等）
├─ User/<账号>/ck.xml            Cookie
├─ User/<账号>/cache.xml         扫描缓存（已忽略主题、回复计数等）
├─ ImageCache/                   图片缓存
├─ tb.db                         SQLite 图片信息数据库
├─ Log/                          保存的日志 HTML
├─ Model/                        图片识别模型
├─ Update/                       更新暂存目录
└─ plugins/                      Python 插件目录（plugins.json 保存启用状态）
```

### 从 C++ 版迁移

1. 关闭旧版程序。
2. 把旧版程序目录下的 `options.xml`、`Option/`、`User/`、`ImageCache/`、`tb.db`、`Model/` 复制到 Python 版的数据目录。
3. 启动 Python 版即可继续使用原有账号、方案与规则。

XML 读写保留原 C++ 版元素名称与结构；未知的规则条件类型会原样保留并写回。插件不同：旧版 DLL 插件无法在 Python 进程中使用，需要改写为下方 Python 插件。

## 更新（GitHub Releases）

更新源为仓库 <https://github.com/tomingqiao/TiebaManager>（`tieba_manager/update.py`）：

- 在 `设置 → 关于&更新` 点击“检查更新”，或在启动时自动检查；程序请求 GitHub 最新的 Release（`releases/latest`）。
- 下载与解压完全在 Python 内完成（`httpx` + `zipfile`）；替换前会备份到 `Backup/`（含 `Restore.bat` 用于还原），完成后重启程序生效。

## 插件开发

将 `*.py` 文件（文件名不要以下划线开头）放入数据目录的 `plugins/` 下。插件管理窗口（主界面“插件”按钮）列出插件、显示描述，并调用插件的设置回调 `on_config(parent)`；`PluginManager` 另外提供启用/禁用、重载与卸载接口，启用状态保存在 `plugins/plugins.json`。

插件必须提供以下任意一种入口：

1. 模块级 `PLUGIN` 对象（`PluginBase` 子类实例，或具有相同可选方法的对象）；
2. 模块级 `register(ctx)` 函数；
3. 仅定义了一个 `PluginBase` 子类（自动实例化）。

### 示例：`PluginBase` 风格

```python
from tieba_manager.plugins import PluginBase


class MyPlugin(PluginBase):
    name = "示例插件"
    version = "1.0"
    description = "记录日志并拦截指定作者的操作"
    author = "you"

    def on_load(self, ctx):
        self.ctx = ctx
        ctx.hook("on_pre_operate", self.pre_operate)
        ctx.hook("post_set_tieba", self.post_set_tieba)

    def on_unload(self):
        pass

    def pre_operate(self, op):
        # 返回 False 可阻止本条操作（删帖/封号/拉黑等）
        return op.obj.author != "bad_user"

    def post_set_tieba(self, forum_name):
        self.ctx.log(f"<font color=green>已确认贴吧：{forum_name}</font>")


PLUGIN = MyPlugin()
```

### 示例：`register(ctx)` 风格

```python
NAME = "示例函数插件"
VERSION = "1.0"
DESCRIPTION = "确认弹窗自动同意"
AUTHOR = "you"


def register(ctx):
    # on_confirm 链式接管：在 UI 确认之后按顺序调用，返回 (accepted, rule_type)
    def force_accept(op, rule_type):
        return True, rule_type

    ctx.hook("confirm", force_accept)  # "confirm" 是 "on_confirm" 的短别名
```

### `ctx` 提供的内容

- `ctx.core`、`ctx.cfg`、`ctx.events`、`ctx.api`、`ctx.operator`、`ctx.paths`
- `ctx.data_dir`：`plugins/` 目录（自动创建），可用于存放插件自己的数据
- `ctx.log(html)`、`ctx.add_confirm(op)`、`ctx.add_operation(op)`、`ctx.fire(name, *args)`
- `ctx.hook(name, callback)` / `ctx.unhook(name, callback)` / `ctx.chain(hook, callback)`

### 事件与钩子

**链式主钩子**（通过 `on_*` 名称或短别名注册，接管/拦截核心行为）：

| 钩子 | 参数 / 返回值 | 语义 |
| --- | --- | --- |
| `on_confirm`（别名 `confirm`） | `(op, rule_type)` → `(accepted, rule_type)` | 先执行原有确认逻辑（默认弹出确认窗），插件依次接管结果；可修改是否接受与规则类型（如改为忽略主题、只删不封等） |
| `on_check_d2f`（别名 `check_d2f`） | `portrait` → `(code, d2f_text, user_name)` | 链式替换 D2F 校验结果；`code`: `>=0` 剩余天数（0 正常），`-1` 超时，`-2` 错误，`-3` 账号注销 |
| 布尔拦截钩子 | 返回 `False` 表示否决 | `on_pre_operate`、`on_pre_ban`、`on_pre_defriend`、`on_pre_delete`、`on_scan_thread_start`、`on_scan_once_start`、`on_pre_scan_all_threads`、`on_pre_scan_thread`、`on_scan_post_page`；多个插件之间为逻辑与，任一返回 `False` 即否决 |
| 通知/广播钩子 | 返回值忽略 | `on_log`、`on_state`、`on_scan_thread_end`、`on_scan_once_end`、`on_reset_thread_states`、`on_thread_state`、`on_scan_thread_state_clear`、`on_confirm_queue_change`、`on_operate_queue_change`、`on_post_ban`、`on_post_defriend`、`on_post_delete`、`on_post_d2y`、`on_play_sound` |

**额外事件**（通过 `ctx.hook(name, cb)` 注册，按注册顺序广播，`ctx.fire(name, ...)` 或核心触发；异常不会影响核心）：

`log`、`scan_thread_start`、`scan_once_start`、`scan_once_end`、`scan_post_page`、`scan_post_thread_end`、`confirm_result`、`operation_queued`、`pre_operate`、`post_d2y`、`confirm_queue_change`、`operate_queue_change`、`scan_thread_end`、`pre_set_tieba`、`post_set_tieba`、`main_dialog_post_init`、`main_dialog_close`、`main_dialog_destroy`。

说明：

- 若事件名同时出现在额外事件中（如 `pre_operate`、`scan_once_start`），使用短名称注册的是**额外通知**；要拦截/接管请使用 `on_pre_operate`、`on_scan_once_start` 等 `on_*` 主钩子名。`on_*` 名称总是主钩子。
- `pre_set_tieba` 的监听器返回 `False` 可阻止确认贴吧（与 C++ 事件一致）。
- `main_dialog_close` 的监听器返回 `False` 可阻止主窗口关闭。
- `main_dialog_post_init` 在主窗口初始化完成且插件加载后触发一次；`main_dialog_destroy` 在主窗口销毁时触发一次。
- 插件中抛出的异常会被记录到 Python 日志，不会中断扫描/操作主流程。
- 插件回调可能运行在后台扫描/操作线程。涉及 Qt 界面操作时，请通过 `ctx.core` 或主窗口的信号/槽或 `ctx.fire` 转回 GUI 线程；仅读写配置、日志、事件等线程安全接口可直接调用。

### 打包为可执行文件

使用 PyInstaller 按 `TiebaManager.spec` 生成 Windows 单目录可执行程序（窗口模式，无控制台）：

```powershell
cd TiebaManager
pip install pyinstaller
.venv\Scripts\pyinstaller.exe --noconfirm --clean TiebaManager.spec
```

生成结果：

```text
dist/TiebaManager/
├─ TiebaManager.exe        可直接双击运行
└─ _internal/              Python 运行时、Qt/OpenCV/aiotieba 等必要模块与图标资源
```

- 已包含必要的 Python 模块与依赖（PySide6、aiotieba、httpx、OpenCV、Pillow、numpy、cryptography、qasync、图标等），并排除了未使用的 Qt 模块。
- 运行时的数据目录默认为 `TiebaManager.exe` 所在目录（与源码运行时的 `TiebaManager/` 结构一致）；也可以把已有的 `options.xml`、`Option/`、`User/`、`tb.db`、`ImageCache/`、`Model/`、`plugins/` 复制到该目录，或用 `--data-dir <目录>` / 环境变量 `TIEBA_MANAGER_DATA` 指定数据目录。
- 如需新的程序图标，修改 `TiebaManager.spec` 中引用的 `res/TiebaManager.ico` 后重新打包。

## 测试

测试使用 `pytest`，GUI 测试在无窗口环境（offscreen）下运行：

```powershell
cd TiebaManager
$env:QT_QPA_PLATFORM = "offscreen"
.venv\Scripts\python.exe -X utf8 -m pytest
```

测试覆盖：配置（全局/用户/缓存/方案/XML 往返与迁移）、规则引擎与条件匹配、更新检查/下载/替换/备份、扫描器与操作器（确认队列、删除/封号/拉黑/D2F、链接解析）、插件系统（加载/钩子链/卸载）、主窗口与确认流程（线程调度、更新状态、关闭事件、工厂注入等），以及独立对话框（确认框、设置、规则/条件编辑、贴吧浏览器、黑名单输入）。

## 与 C++ 版的差异

- **插件**：不再加载原版 DLL 插件（C ABI/`Plugin.h`），改用 `plugins/*.py` 的进程内 Python 插件 API。
- **网络与解析**：贴吧协议、HTTP 请求与图片下载分别由 `aiotieba`、`httpx` 实现，不依赖 `libcurl.dll` / `curl.exe`；工具页不再显示旧版基础库依赖，仅保留缓存管理与 Debug 开关。
- **界面**：Qt Widgets（PySide6）实现，保留原版窗口标题、布局顺序、中文文案、快捷键与事件流程；不再使用 MFC 资源文件。
- **登录**：账号登录改为百度通行证二维码扫码登录（`tieba_manager/api/qrlogin.py`），自动完成扫码状态轮询与 Cookie 获取，不依赖 IE 控件或手工复制 Cookie。
- **更新**：默认从 GitHub Releases（`tomingqiao/TiebaManager`）检查并下载 zip 更新包，`httpx` 下载、`zipfile` 解压后备份替换，无需 `curl.exe`/`7za.exe` 或批处理脚本，重启后生效。旧的 XML/批处理更新函数仍保留以兼容历史配置与测试，但界面默认不再使用。
- **平台工具**：打开链接使用 `QDesktopServices.openUrl`，托盘使用 `QSystemTrayIcon`；没有系统托盘时仅主窗口工作。

## 目录结构（`TiebaManager/`）

```text
run.py                     直接运行入口
tieba_manager/
├─ app.py                  QApplication/事件循环/主窗口与插件装配
├─ paths.py                数据目录布局
├─ models.py               主题/帖子/楼中楼/操作/规则类型常量
├─ utils.py                URL、Cookie、时间、文本、图片辅助函数
├─ update.py               更新检查（GitHub Releases）、httpx 下载、zipfile 解压、备份替换与线程
├─ api/tieba.py            aiotieba 阻塞门面（私有事件循环线程）
├─ api/qrlogin.py          百度通行证扫码登录协议（二维码、轮询、Cookie 换取）
├─ ui/theme.py             白天/黑夜主题（调色板、样式表、日志配色适配）
├─ config/                 全局/用户/方案/缓存配置，XML 读写
├─ core/                   scanner、operator、链接解析、规则引擎、事件、图片缓存/数据库、TiebaCore
├─ plugins/                Python 插件 API 与 PluginManager
└─ ui/                     主窗口、设置、确认框、贴吧浏览器、插件/登录/用户信息/规则编辑等对话框
tests/                     pytest 测试套件
```

## 许可

本项目是 TiebaManager 的衍生作品，按 GPLv2 或更高版本（GPL-2.0-or-later）开源，详见仓库根目录 `LICENSE.txt`。第三方依赖（PySide6、aiotieba、OpenCV 等）遵循各自许可证。
