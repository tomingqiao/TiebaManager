# TiebaManager（贴吧管理器）Python 版

百度贴吧吧务自动扫描与违规处理工具的 Python 桌面重写版。基于原项目[TiebaManager](https://github.com/dog194/TiebaManager)。详细功能说明见 [`TiebaManager/README.md`](TiebaManager/README.md)。

![alt text](main-interface.png)

## 下载使用

在仓库的 **Releases** 页面下载最新版本：

- `TiebaManager-<版本号>-win64.zip`：Windows 64 位可执行程序，解压后运行 `TiebaManager.exe`。
- 程序会在 exe 所在目录保存配置和数据（`options.xml`、`Option/`、`User/`、`ImageCache/`、`tb.db`、`Model/`、`plugins/` 等）。
- 旧版本升级时，把这些数据文件复制到新 exe 同目录即可保留账号、方案和缓存。

## 从源码运行

```powershell
cd TiebaManager
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

## 仓库结构

```text
.github/workflows/release.yml   GitHub Actions 打包发布工作流
TiebaManager/                   程序目录（Python/PySide6）
├─ run.py                       启动入口
├─ tieba_manager/               核心代码、界面、更新模块等
├─ res/                         程序与托盘图标
├─ tests/                       pytest 测试
├─ TiebaManager.spec            PyInstaller 打包配置
├─ requirements.txt / pyproject.toml
└─ README.md                    详细功能、开发与更新说明
LICENSE.txt                     GPLv2 许可证
```
