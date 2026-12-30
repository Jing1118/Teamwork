param(
    [switch]$DryRun,
    [switch]$NoBrowser,
    [switch]$NoPause
)

$ErrorActionPreference = "Continue"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$logFile = Join-Path $here "启动日志.txt"

function Log([string]$text, [string]$color = "Gray") {
    Write-Host $text -ForegroundColor $color
    try { Add-Content -LiteralPath $logFile -Value $text -Encoding UTF8 -ErrorAction Stop } catch { }
}

function Popup([string]$msg, [string]$title) {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        [System.Windows.Forms.MessageBox]::Show($msg, $title, "OK", "Warning") | Out-Null
    } catch { }
}

function Fail([string]$msg) {
    Log ""
    Log ("[x] " + $msg) "Red"
    Log ("    详细日志：" + $logFile)
    if (-not $DryRun -and -not $NoPause) {
        Popup ($msg + "`n`n（详细日志已写入：启动日志.txt）") "启动失败"
        Read-Host "按回车退出"
    }
    exit 1
}

try { Set-Content -LiteralPath $logFile -Value ("[" + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + "] 启动开始") -Encoding UTF8 -ErrorAction Stop } catch { }

Log ""
Log "================================================" "Cyan"
Log "  ProCode Workflow 多智能体开发编排器" "Cyan"
Log "  第五组 · 一键启动" "Cyan"
Log "================================================" "Cyan"
Log ""

# ---------- 0. 是否从压缩包里直接运行 ----------
if ($here -match '\\AppData\\Local\\Temp\\' -or $here -match '\\Temp\\' -or $here -match '\.zip\\') {
    Fail ("看起来你是直接从压缩包里双击运行的。`n临时目录：" + $here + "`n" +
          "请先把压缩包「全部解压」到一个正常文件夹（比如桌面），再双击里面的 启动.bat。")
}

# ---------- 1. 判断目录形态 ----------
if (Test-Path (Join-Path $here "workflow\backend\main.py")) {
    $backend = Join-Path $here "workflow\backend"
    $frontend = Join-Path $here "workflow\frontend"
    Log ("运行形态：交付包（" + $here + "）")
} elseif (Test-Path (Join-Path $here "A-后端调度引擎\backend\main.py")) {
    $backend = Join-Path $here "A-后端调度引擎\backend"
    $frontend = Join-Path $here "frontend"
    Log ("运行形态：桌面工程（" + $here + "）")
} else {
    Fail ("找不到后端。`n当前目录：" + $here + "`n" +
          "期望本目录下有「workflow\backend」或「A-后端调度引擎\backend」。`n" +
          "如果你是从压缩包里点的，请先右键「全部解压」。")
}

if (-not (Test-Path (Join-Path $frontend "package.json"))) {
    Fail ("找不到前端：" + $frontend + "`n请确认 frontend 文件夹和本文件在同一层。")
}

# ---------- 2. Python ----------
# 评审/代码生成依赖 openai；缺库会静默回退 MockLLM，表现为“评审秒出、全是模板”。
# 因此优先挑已装 openai 的解释器；都没有就对默认 Python 自动安装一次。
$pyCandidates = @()
$p = Get-Command python -ErrorAction SilentlyContinue
if ($p) { $pyCandidates += $p.Source }
$p = Get-Command py -ErrorAction SilentlyContinue
if ($p) { $pyCandidates += $p.Source }
$wbPy = Join-Path $env:USERPROFILE ".workbuddy\binaries\python\versions"
if (Test-Path $wbPy) {
    Get-ChildItem $wbPy -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        ForEach-Object { $c = Join-Path $_.FullName "python.exe"; if (Test-Path $c) { $pyCandidates += $c } }
}
function Test-PyOpenAI([string]$exe, [string]$arg) {
    try {
        $out = & $exe $arg -c "import openai" 2>&1
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}
$pyExe = $null; $pyArg = ""
foreach ($c in $pyCandidates) {
    if (-not (Test-Path $c)) { continue }
    $arg = ""
    if ((Split-Path -Leaf $c) -ieq "py.exe") { $arg = "-3" }
    if (Test-PyOpenAI $c $arg) { $pyExe = $c; $pyArg = $arg; break }
}
if (-not $pyExe) {
    $def = Get-Command python -ErrorAction SilentlyContinue
    if ($def) {
        Log "[!] 检测到 Python 缺少 openai 库，正在自动安装（仅需一次）" "Yellow"
        & $def.Source -m pip install "openai>=1.50,<2" "pydantic>=2" 2>&1 | Out-Null
        if (Test-PyOpenAI $def.Source "") { $pyExe = $def.Source }
    }
}
if (-not $pyExe) {
    Fail "没有找到可用的 Python（需 openai 库）。`n请安装 Python 3.9+ 后执行：python -m pip install openai"
}

# AutoGen 0.2 真框架（GroupChat）。Python 3.13 官方 wheel 限制 <3.13，需 --ignore-requires-python。
# 失败不阻断：内置群聊回退同样逐条调用真实模型发言，只是框架名不同。
function Test-PyAutogen([string]$exe, [string]$arg) {
    try {
        & $exe $arg -c "from autogen import GroupChat, GroupChatManager, ConversableAgent" 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}
if (-not (Test-PyAutogen $pyExe $pyArg)) {
    Log "[!] 缺少 AutoGen 框架，正在自动安装（仅需一次，失败会自动用内置群聊回退）" "Yellow"
    & $pyExe $pyArg -m pip install --ignore-requires-python --no-deps "pyautogen==0.2.35" 2>&1 | Out-Null
    & $pyExe $pyArg -m pip install --no-deps diskcache termcolor docker flaml tiktoken 2>&1 | Out-Null
    if (Test-PyAutogen $pyExe $pyArg) { Log "[ok] AutoGen 0.2 真框架已就绪" "Green" }
    else { Log "[!] AutoGen 安装未成功，将用内置群聊回退（发言仍走真实模型）" "Yellow" }
}

# ---------- 3. Node（Vite 5 需要 18+）----------
function Get-NodeMajor([string]$exe) {
    try {
        $v = (& $exe --version 2>$null) -join ""
        if ($v -match "v(\d+)\.") { return [int]$Matches[1] }
    } catch { }
    return 0
}

$cands = @()
$pathNode = Get-Command node -ErrorAction SilentlyContinue
if ($pathNode) { $cands += $pathNode.Source }
$cands += (Join-Path $here "node\node.exe")
if ($env:LOCALAPPDATA) { $cands += (Join-Path $env:LOCALAPPDATA "node-v20\node.exe") }
if (Test-Path "D:\nvm") {
    Get-ChildItem "D:\nvm" -Directory -Filter "v*" -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending |
        ForEach-Object { $cands += (Join-Path $_.FullName "node.exe") }
}
$cands += ("C:\Users\" + $env:USERNAME + "\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe")

$nodeExe = $null; $nodeMajor = 0
$pathMajor = 0
if ($pathNode) { $pathMajor = Get-NodeMajor $pathNode.Source }
foreach ($c in $cands) {
    if (-not (Test-Path $c)) { continue }
    $m = Get-NodeMajor $c
    if ($m -ge 18) { $nodeExe = $c; $nodeMajor = $m; break }
}

if (-not $nodeExe) {
    $shown = if ($pathNode) { "v" + $pathMajor } else { "未安装" }
    Fail ("Node 版本不满足（当前 " + $shown + "，Vite 5 需要 18 或更高）。`n" +
          "请到 https://nodejs.org/zh-cn 下载 Node 20 LTS，安装后重开窗口再运行。")
}

$nodeDir = Split-Path -Parent $nodeExe
$npmCmd = Join-Path $nodeDir "npm.cmd"
if (-not (Test-Path $npmCmd)) {
    $n = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($n) { $npmCmd = $n.Source }
}

Log ("Python : " + $pyExe)
Log ("Node   : " + $nodeExe + "  (v" + $nodeMajor + ")")
Log ("后端   : " + $backend)
Log ("前端   : " + $frontend)
if ($pathMajor -gt 0 -and $pathMajor -lt 18) {
    Log ("[i] 默认 node 是 v" + $pathMajor + "，已自动改用 v" + $nodeMajor) "Yellow"
}

function Test-Port([int]$port) {
    try { $c = New-Object System.Net.Sockets.TcpClient; $c.Connect("127.0.0.1", $port); $c.Close(); return $true } catch { return $false }
}
function Test-BackendAlive() {
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/health" -UseBasicParsing -TimeoutSec 3
        $j = $r.Content | ConvertFrom-Json
        return ($r.StatusCode -eq 200 -and $j.ok -eq $true -and $j.modules.A_graph -eq $true -and $j.fast -eq $true)
    } catch { return $false }
}
function Test-FrontendAlive() {
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:5173/" -UseBasicParsing -TimeoutSec 3
        return ($r.StatusCode -eq 200 -and $r.Content -like "*ProCode Workflow*")
    } catch { return $false }
}
function Get-PortPid([int]$port) {
    try {
        $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop | Select-Object -First 1
        if ($c) { return [int]$c.OwningProcess }
    } catch { }
    return 0
}
# 源码比进程新 => 是旧代码在服务，必须重启，不能复用（否则改过的修复永远不生效）
function Test-StaleService([int]$port, [string[]]$paths) {
    $ownerPid = Get-PortPid $port
    if (-not $ownerPid) { return $false }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ownerPid" -ErrorAction SilentlyContinue
    if (-not $proc) { return $false }
    $start = $proc.CreationDate
    foreach ($p in $paths) {
        if (-not (Test-Path -LiteralPath $p)) { continue }
        foreach ($f in @(Get-Item -LiteralPath $p -ErrorAction SilentlyContinue)) {
            if ($f.LastWriteTime -gt $start) { return $true }
        }
    }
    return $false
}
function Stop-StaleService([int]$port) {
    $ownerPid = Get-PortPid $port
    if ($ownerPid) {
        Log ("[i] 关闭陈旧服务 PID " + $ownerPid + "（端口 " + $port + "）…") "Yellow"
        Stop-Process -Id $ownerPid -Force -ErrorAction SilentlyContinue
        for ($i = 0; $i -lt 10; $i++) {
            Start-Sleep -Milliseconds 400
            if (-not (Test-Port $port)) { break }
        }
    }
}

# 端口占用不能只靠 TCP 探测：先确认是不是本项目自己的旧服务。
# 本项目旧服务若比源码陈旧则自动重启（避免修复不生效）；不是本项目服务则明确失败。
$backendPaths = @(Get-ChildItem -LiteralPath $backend -Filter "*.py" -File -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
$srcDir = Join-Path $frontend "src"
$frontendPaths = @()
if (Test-Path -LiteralPath $srcDir) {
    $frontendPaths += @(Get-ChildItem -LiteralPath $srcDir -Filter "*.vue" -File -Recurse -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    $frontendPaths += @(Get-ChildItem -LiteralPath $srcDir -Filter "*.js" -File -Recurse -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
}
$frontendCfg = Join-Path $frontend "vite.config.js"
if (Test-Path -LiteralPath $frontendCfg) { $frontendPaths += $frontendCfg }

$backendAlive = $false
$frontendAlive = $false
if (Test-Port 8000) {
    $backendAlive = Test-BackendAlive
    if ($backendAlive) {
        if (Test-StaleService 8000 $backendPaths) {
            Stop-StaleService 8000
            $backendAlive = $false
            Log "[i] 旧后端加载的是修改前的代码，已关闭，将用最新代码重启" "Yellow"
        } else {
            Log "[i] 8000 已是本项目后端且代码最新，本次跳过重复启动" "Cyan"
        }
    } else {
        Fail "端口 8000 已被其他程序占用。请先关掉占用 8000 的旧窗口/程序，再运行本脚本。"
    }
}
if (Test-Port 5173) {
    $frontendAlive = Test-FrontendAlive
    if ($frontendAlive) {
        if (Test-StaleService 5173 $frontendPaths) {
            Stop-StaleService 5173
            $frontendAlive = $false
            Log "[i] 旧前端加载的是修改前的代码，已关闭，将用最新代码重启" "Yellow"
        } else {
            Log "[i] 5173 已是本项目前端且代码最新，本次跳过重复启动" "Cyan"
        }
    } else {
        Fail "端口 5173 已被其他程序占用。请先关掉占用 5173 的旧窗口/程序，再运行本脚本。"
    }
}

$needInstall = -not (Test-Path (Join-Path $frontend "node_modules"))
if ($needInstall) { Log "[!] 第一次运行需要安装前端依赖（npm install，1~3 分钟，只做一次）" "Yellow" }

$backendLog = Join-Path $here "后端运行日志.txt"
$frontendLog = Join-Path $here "前端日志.txt"
try {
    Add-Content -LiteralPath $backendLog -Value ("`n===== " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " 后端启动 =====") -Encoding UTF8 -ErrorAction Stop
    Add-Content -LiteralPath $frontendLog -Value ("`n===== " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " 前端启动 =====") -Encoding UTF8 -ErrorAction Stop
} catch { }
# 后台静默运行：不再弹出「后端」「前端」黑窗口，避免误关导致页面显示未连接后端。
$backendCmd = '/c cd /d "' + $backend + '" && set "FAST=1" && "' + $pyExe + '" ' + $pyArg + ' main.py >> "' + $backendLog + '" 2>&1'
if ($pathNode -and $nodeExe -eq $pathNode.Source) {
    $frontendCore = 'npm run dev'
} else {
    $frontendCore = '"' + $nodeExe + '" node_modules\vite\bin\vite.js'
}
$frontendCmd = '/c cd /d "' + $frontend + '" && ' + $frontendCore + ' >> "' + $frontendLog + '" 2>&1'

if ($DryRun) {
    Log "--- DryRun ---" "Magenta"
    Log ("backend : cmd.exe " + $backendCmd)
    Log ("frontend: cmd.exe " + $frontendCmd)
    Log ("needInstall: " + $needInstall)
    exit 0
}

# ---------- 4. 起后端 ----------
$env:FAST = "1"
if ($backendAlive) {
    Log "[1/3] 后端已在运行，跳过重复启动" "Green"
} else {
    try {
        Start-Process -FilePath "cmd.exe" -ArgumentList $backendCmd -WorkingDirectory $backend -WindowStyle Hidden -ErrorAction Stop
    } catch {
        Fail ("后端窗口启动失败：" + $_.Exception.Message)
    }
    Log "[1/3] 后端在后台启动中…" "Green"
    # 真实后端加载 AutoGen/openai 可能要 1~2 分钟，不能再死等 4 秒就误判失败。
    # 轮询 /api/health 直到真正 ok（最多 120 秒）。
    $waited = 0
    while ($waited -lt 120) {
        Start-Sleep -Seconds 3
        $waited += 3
        if (Test-BackendAlive) {
            Log ("[1/3] 后端已就绪（等待 " + $waited + " 秒）") "Green"
            break
        }
        if ($waited % 15 -eq 0) { Log ("    仍在等待后端就绪… " + $waited + " 秒") "Yellow" }
    }
    if (-not (Test-BackendAlive)) {
        Log "[!] 后端 120 秒内未就绪，请查看「后端运行日志.txt」（常见：Python 缺 openai/autogen 依赖）" "Yellow"
    }
}

# ---------- 5. 起前端 ----------
if ($frontendAlive) {
    Log "[2/3] 前端已在运行，跳过重复启动" "Green"
} else {
    if ($needInstall) {
        $installCmd = '/k title 前端 && cd /d "' + $frontend + '" && "' + $npmCmd + '" install && ' + $frontendCore + ' >> "' + $frontendLog + '" 2>&1'
        Start-Process -FilePath "cmd.exe" -ArgumentList $installCmd -WorkingDirectory $frontend -WindowStyle Hidden
    } else {
        Start-Process -FilePath "cmd.exe" -ArgumentList $frontendCmd -WorkingDirectory $frontend -WindowStyle Hidden
    }
    Log "[2/3] 前端在后台启动中…" "Green"

    $wait = if ($needInstall) { 20 } else { 8 }
    Start-Sleep -Seconds $wait
}

if (-not $NoBrowser) {
    try { Start-Process "http://127.0.0.1:5173" } catch { }
}
Log "[3/3] 地址：http://127.0.0.1:5173" "Green"
Log ""
Log ("后端 8000：" + $(if (Test-BackendAlive) { "已就绪（health 正常）" } elseif (Test-Port 8000) { "端口已监听但 health 未通过（可能仍在初始化）" } else { "还没起来（看「后端运行日志.txt」）" }))
Log ("前端 5173：" + $(if (Test-FrontendAlive) { "已就绪" } elseif (Test-Port 5173) { "端口已监听但页面未就绪" } else { "还没起来（第一次 npm install 可能还在跑）" }))
Log ""
Log "看到页面右上角「后端在线」就成功了。" "Cyan"
Log "服务已在后台静默运行；停止服务请双击「停止.bat」。"
Log ""
if (-not $NoPause) { Read-Host "按回车关闭本窗口（不影响上面两个服务）" }
