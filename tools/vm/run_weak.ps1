# Host side: turn a clean Hyper-V machine into a weak computer (one core,
# capped; little memory; Hyper-V has no graphics card anyway), run
# guest_weak_probe.ps1 there on two builds, bring the results back - and
# leave the machine exactly as it was found (its settings too: a checkpoint
# keeps them).
#   powershell -File run_weak.ps1 -VMName csharf-w10 -Clean clean-w10-hebrew -A ...\2049.exe -B ...\2049.exe -Out ...
param(
  [Parameter(Mandatory)] [string]$VMName,
  [Parameter(Mandatory)] [string]$Clean,
  [Parameter(Mandatory)] [string]$A,
  [Parameter(Mandatory)] [string]$B,
  [Parameter(Mandatory)] [string]$Out,
  [int]$CpuPercent = 30,
  [long]$MemoryMB = 2048
)
$ErrorActionPreference = 'Stop'
. D:\Claude\vm\vmtools.ps1
New-Item -ItemType Directory -Force $Out | Out-Null
function Say([string]$s) { "$(Get-Date -Format HH:mm:ss) $s" | Tee-Object -FilePath (Join-Path $Out 'host.log') -Append }

$vm = Get-VM $VMName
$keep = '2049-weak-keep-' + (Get-Date -Format 'yyyyMMdd-HHmm')
Say "machine $VMName was $($vm.State), $($vm.ProcessorCount) cores, $([math]::Round($vm.MemoryStartup/1MB)) MB; keeping it as checkpoint $keep"
Checkpoint-VM -Name $VMName -SnapshotName $keep
try {
  Restore-VMSnapshot -VMName $VMName -Name $Clean -Confirm:$false
  $st = (Get-VM $VMName).State
  if ($st -eq 'Saved') { Remove-VMSavedState -VMName $VMName }
  elseif ($st -eq 'Running') { Stop-VM $VMName -TurnOff -Force }
  Set-VMProcessor -VMName $VMName -Count 1 -Maximum $CpuPercent -Reserve 0
  Set-VMMemory -VMName $VMName -DynamicMemoryEnabled $false -StartupBytes ($MemoryMB * 1MB)
  Say "weak machine: 1 core at most $CpuPercent% of a host core, $MemoryMB MB; booting"
  Start-VM $VMName
  $cred = Get-BenchCred
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $s = $null
  while (-not $s -and $sw.Elapsed.TotalSeconds -lt 900) {
    try { $s = New-PSSession -VMName $VMName -Credential $cred -ErrorAction Stop } catch { Start-Sleep -Seconds 10 }
  }
  if (-not $s) { throw 'PowerShell Direct never came up' }
  Say "guest reachable after $([int]$sw.Elapsed.TotalSeconds)s; letting the desktop settle"
  # a cold boot on one slow core: the logon and its first-run work take a while
  $idle = 0
  for ($i = 0; $i -lt 60 -and $idle -lt 3; $i++) {
    Start-Sleep -Seconds 10
    $load = Invoke-Command -Session $s { (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average }
    if ($load -lt 30) { $idle++ } else { $idle = 0 }
  }
  Say "desktop settled (last load $load%)"
  Invoke-Command -Session $s { Remove-Item C:\bench -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory C:\bench\A, C:\bench\B | Out-Null }
  Copy-Item $A -Destination 'C:\bench\A\2049.exe' -ToSession $s
  Copy-Item $B -Destination 'C:\bench\B\2049.exe' -ToSession $s
  Copy-Item (Join-Path $PSScriptRoot 'guest_weak_probe.ps1') -Destination C:\bench\guest.ps1 -ToSession $s
  Say "running the probe on the user desktop"
  $r = Invoke-BenchDesktop -VMName $VMName -Exe 'powershell.exe' -Arguments '-NoProfile -ExecutionPolicy Bypass -File C:\bench\guest.ps1' -WaitSeconds 2400
  Say "task result $($r.LastResult) state $($r.State)"
  Save-BenchScreen -VMName $VMName -Path (Join-Path $Out 'vm_screen.png') | Out-Null
  Copy-Item -FromSession $s -Path 'C:\bench\out\*' -Destination $Out -Recurse -Force
  Remove-PSSession $s
  Get-Content (Join-Path $Out 'results.txt') -Encoding UTF8 | ForEach-Object { Say $_ }
} finally {
  Say "restoring $VMName to how it was"
  if ((Get-VM $VMName).State -ne 'Off') { Stop-VM $VMName -TurnOff -Force }
  Restore-VMSnapshot -VMName $VMName -Name $keep -Confirm:$false
  Remove-VMSnapshot -VMName $VMName -Name $keep -Confirm:$false
  $v = Get-VM $VMName
  Say "machine state now: $($v.State), $($v.ProcessorCount) cores, $([math]::Round($v.MemoryStartup/1MB)) MB"
}
