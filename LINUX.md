# Linux 发布部署a

## 安装

建议使用 Python 3.10 或更高版本，并在项目目录创建虚拟环境：

```bash
python3 --version
python3.10 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install chromium
```

项目使用了 Python 3.10 的类型语法。系统自带的旧版 `python`（例如 Python 2.7、3.6）不能运行本项目。激活虚拟环境后，`python --version` 应显示 3.10 或更高版本。

在 Ubuntu/Debian 上可以用 `python -m playwright install --with-deps chromium` 同时安装系统运行库。Anolis、CentOS、Rocky、AlmaLinux 等没有 `apt-get` 的发行版不要使用 `--with-deps`；先用系统包管理器安装 Chromium 运行库，或者安装系统 Chromium 并通过 `TOUTIAO_BROWSER_PATH` 指定其路径。

## 首次登录

桌面 Linux 可以显示浏览器并扫码：

```bash
python main.py login --headed
```

没有 `DISPLAY` 的服务器会自动使用无头模式：

```bash
python main.py login
```

登录页面会保存到 `outputs/<时间>/scans/login_qr.png`。打开该图片扫码，进程会等待最多五分钟。登录成功后，会话保存到 `data/session/toutiao_state.json`。该文件包含登录凭据，不要提交或发送给其他人。

也可以在带桌面的 Linux 机器完成登录，然后将 `toutiao_state.json` 安全地复制到服务器相同目录。不要从 Windows 复制旧的 Chromium `browser_data` 目录。

## 发布

```bash
python main.py publish path/to/article.json
python main.py publish path/to/article.json --headless
python run_publish.py --headless
```

无 `DISPLAY` 的 Linux 默认无头运行。需要通过 Xvfb 调试页面时，可以使用：

```bash
xvfb-run -a python main.py publish path/to/article.json --headed
```

若使用系统安装的 Chromium，可以指定可执行文件：

```bash
export TOUTIAO_BROWSER_PATH=/usr/bin/chromium
```

可用环境变量：

- `TOUTIAO_HEADLESS=true|false`：设置默认浏览器模式。
- `TOUTIAO_BROWSER_PATH=/path/to/chromium`：使用指定 Chromium。
- `TOUTIAO_BROWSER_CHANNEL=chrome`：使用 Playwright 浏览器频道。

容器内以 root 用户运行时，发布器会自动添加 Chromium 的 `--no-sandbox` 参数；普通 Linux 用户不会添加该参数。
