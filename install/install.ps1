# Windows 一键安装或升级：小狼毫（Weasel）+ 万象拼音 Base + 语法模型 + 个人配置/词库，并部署验证。
# 重复运行是安全的：已有 Rime 目录先备份（不含 build 和模型），用户词库 *.userdb 不会被覆盖。
param(
    [string]$WanxiangVersion = 'v18.4.0',  # 万象发布标签
    [switch]$UpdateModel,                  # 重新下载语法模型（默认已有就跳过）
    [string]$ConfigDir = ''                # 可选：私有配置/同步仓根目录（含 config/*.yaml 和可选 dicts/*.dict.yaml）
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$kitRoot = Split-Path -Parent $PSScriptRoot
$rime = Join-Path $env:APPDATA 'Rime'

# 1. 小狼毫
$weaselKey = 'HKLM:\SOFTWARE\WOW6432Node\Rime\Weasel'
if (-not (Test-Path $weaselKey)) {
    winget install --id Rime.Weasel -e --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw "winget 安装小狼毫失败：$LASTEXITCODE" }
}
$weaselRoot = (Get-ItemProperty $weaselKey).WeaselRoot
$deployer = Join-Path $weaselRoot 'WeaselDeployer.exe'

# 2. 备份已有用户目录
if (Get-ChildItem $rime -Filter '*.yaml' -ErrorAction SilentlyContinue) {
    $backup = "$rime.backup-$(Get-Date -Format yyyyMMdd-HHmmss)"
    robocopy $rime $backup /E /XD build /XF *.gram /NFL /NDL /NJH /NJS | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "备份 $rime 失败：robocopy $LASTEXITCODE" }
    Write-Host "已备份到 $backup"
}
[void](New-Item -ItemType Directory -Force $rime)

# 3. 万象方案主体
$work = Join-Path $env:TEMP "rime-wanxiang-$WanxiangVersion"
[void](New-Item -ItemType Directory -Force $work)
$zip = Join-Path $work 'rime-wanxiang-base.zip'
curl.exe -fsSL -o $zip "https://github.com/amzxyz/rime-wanxiang/releases/download/$WanxiangVersion/rime-wanxiang-base.zip"
if ($LASTEXITCODE -ne 0) { throw "下载万象 $WanxiangVersion 失败：curl $LASTEXITCODE" }
Expand-Archive $zip (Join-Path $work 'base') -Force
Get-ChildItem (Join-Path $work 'base') | Where-Object Name -notin 'README.md', 'AGENTS.md' | Copy-Item -Destination $rime -Recurse -Force

# 4. 语法模型（约 380 MB）
$gram = Join-Path $rime 'wanxiang-lts-zh-hans.gram'
if ($UpdateModel -or -not (Test-Path $gram)) {
    $server = Join-Path $weaselRoot 'WeaselServer.exe'
    if (Test-Path $gram) { & $server /q; Start-Sleep -Seconds 2 }
    curl.exe -fL -o "$gram.download" 'https://github.com/amzxyz/rime-wanxiang-data/releases/download/LTS/wanxiang-lts-zh-hans.gram'
    if ($LASTEXITCODE -ne 0) { throw "下载语法模型失败：curl $LASTEXITCODE" }
    Move-Item "$gram.download" $gram -Force
    Start-Process $server
}

# 5. 配置与扩展词库（优先使用 -ConfigDir，否则使用 examples/ 模板）
$cfgSource = if ($ConfigDir) { Join-Path $ConfigDir 'config' } else { Join-Path $kitRoot 'examples' }
if (Test-Path $cfgSource) {
    Get-ChildItem $cfgSource -Filter '*.yaml' | Where-Object Name -ne 'squirrel.custom.yaml' | Copy-Item -Destination $rime -Force
}
$hasCustomDict = $false
if ($ConfigDir) {
    foreach ($sub in @('dicts', 'data')) {
        $d = Join-Path $ConfigDir $sub
        if (Test-Path $d) {
            $files = Get-ChildItem $d -Filter '*.dict.yaml' -ErrorAction SilentlyContinue
            if ($files) {
                $files | Copy-Item -Destination $rime -Force
                $hasCustomDict = $true
            }
        }
    }
    $luaSrc = Join-Path $ConfigDir 'lua'
    if (Test-Path $luaSrc) {
        New-Item -ItemType Directory -Force -Path (Join-Path $rime 'lua') | Out-Null
        Get-ChildItem $luaSrc -Filter '*.lua' | Copy-Item -Destination (Join-Path $rime 'lua') -Force
    }
}

# 6. 部署（必须直接传递 /deploy，避免 Git Bash 路径改写）
Remove-Item (Join-Path $rime 'build') -Recurse -Force -ErrorAction SilentlyContinue
$p = Start-Process $deployer -ArgumentList '/deploy' -PassThru -Wait
if ($p.ExitCode -ne 0) { throw "部署失败：WeaselDeployer 退出码 $($p.ExitCode)，日志在 $env:TEMP\rime.weasel" }

# 7. 验证编译结果
$build = Join-Path $rime 'build'
$checks = [ordered]@{
    '方案列表只有万象' = (Get-Content (Join-Path $build 'default.yaml') -Raw -Encoding utf8) -match 'schema_list:\s*\r?\n\s*- schema: wanxiang\s*(\r?\n\S|\z)'
    '语法模型已挂载'   = (Get-Content (Join-Path $build 'wanxiang.schema.yaml') -Raw -Encoding utf8) -match 'language: "?wanxiang-lts-zh-hans'
}
if ($hasCustomDict -and (Test-Path (Join-Path $rime 'mspy_import.dict.yaml'))) {
    $checks['导入词库已编译'] = Test-Path (Join-Path $build 'mspy_import.table.bin')
}
$checks.GetEnumerator() | ForEach-Object { Write-Host ("{0} {1}" -f $(if ($_.Value) { 'OK  ' } else { 'FAIL' }), $_.Key) }
if ($checks.Values -contains $false) { throw '部署后的检查没有全部通过' }
Write-Host '完成：按 Win+空格 切到小狼毫即可使用'
