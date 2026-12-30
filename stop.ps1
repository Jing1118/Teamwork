$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$targets = @(
    @{ Port = 8000; Pattern = 'main\.py' },
    @{ Port = 5173; Pattern = 'vite(\.js)?|npm.*dev|node.*vite' }
)

foreach ($target in $targets) {
    $connections = @(Get-NetTCPConnection -LocalPort $target.Port -State Listen -ErrorAction SilentlyContinue)
    if (-not $connections) {
        Write-Host ("Port " + $target.Port + ": not running")
        continue
    }

    foreach ($connection in $connections) {
        $processId = $connection.OwningProcess
        $process = Get-CimInstance Win32_Process -Filter ("ProcessId = " + $processId) -ErrorAction SilentlyContinue
        if (-not $process) {
            Write-Host ("Port " + $target.Port + ": process " + $processId + " already exited")
            continue
        }
        if ($process.CommandLine -match $target.Pattern) {
            Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
            Write-Host ("Port " + $target.Port + ": stopped PID " + $processId)
        } else {
            Write-Host ("Port " + $target.Port + ": occupied by unrelated process PID " + $processId + "; left untouched")
        }
    }
}
