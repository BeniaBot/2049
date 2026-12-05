# Runs INSIDE a test VM set up as a weak computer (one slow core, little
# memory, no graphics card): how do two builds behave there?
# C:\bench\A = the previous release, C:\bench\B = the candidate - same machine,
# same moment, so a difference between them is the build's.
# For each build: three starts (time to a visible window), a minute at rest
# (CPU), a burst of human-fast moves (CPU, moves that landed, slow frames,
# whether the game lowered its drawing quality), memory; for B also the
# pilot flying for 30 seconds in its own window (both processes counted),
# and after closing: nothing of it left behind.
$ErrorActionPreference = 'Stop'
$out = 'C:\bench\out'
New-Item -ItemType Directory -Force $out | Out-Null
$log = Join-Path $out 'results.txt'
Set-Content $log -Value "" -Encoding UTF8
function Note([string]$s) { Add-Content $log -Value $s -Encoding UTF8 }
Add-Type -TypeDefinition @'
using System; using System.Text; using System.Runtime.InteropServices;
public static class W {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static IntPtr Find() { IntPtr f = IntPtr.Zero;
    EnumWindows((h, l) => { var c = new StringBuilder(64); GetClassNameW(h, c, 64); var t = new StringBuilder(64); GetWindowTextW(h, t, 64);
      if (c.ToString() == "pygame" && t.ToString() == "2049" && IsWindowVisible(h)) { f = h; return false; } return true; }, IntPtr.Zero);
    return f; }
  public static void Down(IntPtr h, int vk, int sc) { PostMessageW(h, 0x100, (IntPtr)vk, (IntPtr)(1 | (sc << 16) | (1 << 24))); }
  public static void Up(IntPtr h, int vk, int sc) { PostMessageW(h, 0x101, (IntPtr)vk, (IntPtr)(1 | (sc << 16) | (1 << 24) | (1 << 30) | (1 << 31))); }
  public static void Click(IntPtr h, int x, int y) { IntPtr p = (IntPtr)((y << 16) | (x & 0xFFFF));
    PostMessageW(h, 0x200, IntPtr.Zero, p); PostMessageW(h, 0x201, (IntPtr)1, p); PostMessageW(h, 0x202, IntPtr.Zero, p); }
}
'@
$KEYS = @{ left = @(0x25,0x4B); up = @(0x26,0x48); right = @(0x27,0x4D); down = @(0x28,0x50) }
function Tap($h, $k, [int]$gap) { $v = $KEYS[$k]; [W]::Down($h, $v[0], $v[1]); Start-Sleep -Milliseconds 25; [W]::Up($h, $v[0], $v[1]); Start-Sleep -Milliseconds $gap }
function Wait-Window([int]$secs) {
  $sw = [Diagnostics.Stopwatch]::StartNew()
  do { $h = [W]::Find(); if ($h -ne [IntPtr]::Zero) { return $h }; Start-Sleep -Milliseconds 50 } while ($sw.Elapsed.TotalSeconds -lt $secs)
  return [IntPtr]::Zero
}
function Close-Game($h) {
  [W]::PostMessageW($h, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ((Get-Process 2049 -ErrorAction SilentlyContinue) -and $sw.Elapsed.TotalSeconds -lt 30) { Start-Sleep -Milliseconds 250 }
  Get-Process 2049 -ErrorAction SilentlyContinue | Stop-Process -Force
}
# the game and, when it flies, the pilot's own window ("2049 Pilot.exe") - both count
$PROCS = @('2049', '2049 Pilot')
function CpuNow { (Get-Process -Name $PROCS -ErrorAction SilentlyContinue | ForEach-Object { $_.TotalProcessorTime.TotalSeconds } | Measure-Object -Sum).Sum }
function Cpu-Of([scriptblock]$what) {
  $c0 = CpuNow
  $sw = [Diagnostics.Stopwatch]::StartNew(); & $what; $secs = $sw.Elapsed.TotalSeconds
  $c1 = CpuNow
  [math]::Round(100 * ($c1 - $c0) / $secs / [Environment]::ProcessorCount, 0)
}
function MemMB { [math]::Round(((Get-Process -Name $PROCS -ErrorAction SilentlyContinue | Measure-Object -Property PeakWorkingSet64 -Sum).Sum) / 1MB, 0) }
$data = Join-Path $env:APPDATA '2049'
function Saved { Get-Content (Join-Path $data '2049_game.json') -Raw -Encoding UTF8 | ConvertFrom-Json }
function Quality { try { (Get-Content (Join-Path $data '2049_config.json') -Raw -Encoding UTF8 | ConvertFrom-Json).render_quality } catch { '-' } }

Note ("machine: {0} core(s), {1:N1} GB, {2}" -f [Environment]::ProcessorCount,
  ((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB), (Get-CimInstance Win32_VideoController | Select-Object -First 1).Name)
try {
  foreach ($build in 'A', 'B') {
    $exe = "C:\bench\$build\2049.exe"
    Note "== $build  $((Get-Item $exe).VersionInfo.ProductVersion)"
    Remove-Item $data -Recurse -Force -ErrorAction SilentlyContinue
    # --- starts: the first one is a first run (no data yet)
    $starts = @()
    for ($i = 0; $i -lt 3; $i++) {
      $tr = Join-Path $out ("start_{0}_{1}.txt" -f $build, $i)
      $env:TWENTY49_TRACE = $tr; Remove-Item Env:\TWENTY49_TRACE_INPUT -ErrorAction SilentlyContinue
      $sw = [Diagnostics.Stopwatch]::StartNew()
      Start-Process $exe | Out-Null
      $h = Wait-Window 120
      $starts += [math]::Round($sw.Elapsed.TotalSeconds, 1)
      Start-Sleep -Seconds 4; Close-Game $h; Start-Sleep -Seconds 2
    }
    Note ("start (s, to a visible window): " + ($starts -join ' / '))
    # --- rest, then a fast burst
    $tr = Join-Path $out ("play_{0}.txt" -f $build)
    $env:TWENTY49_TRACE = $tr; $env:TWENTY49_TRACE_INPUT = "1"
    Start-Process $exe | Out-Null; $h = Wait-Window 120; Start-Sleep -Seconds 8
    $rest = Cpu-Of { Start-Sleep -Seconds 30 }
    Note "at rest: $rest% of the CPU"
    $m0 = (Saved).moves
    $seq = 'down','left','down','right'
    $play = Cpu-Of { for ($i = 0; $i -lt 80; $i++) { Tap $h $seq[$i % 4] 125 } }
    Start-Sleep -Seconds 2
    Note "playing (80 keys, 150 ms apart): $play% of the CPU"
    $mem = MemMB
    # --- B only: the pilot, 30 s
    if ($build -eq 'B') {
      # the pilot flies in its own window. A clean config has it off and
      # there is no mouse here: TWENTY49_PILOT_FLY makes the game open it
      # and fly by itself
      Close-Game $h; Start-Sleep -Seconds 1
      $env:TWENTY49_PILOT_FLY = "1"
      Start-Process $exe | Out-Null; $h = Wait-Window 120
      Remove-Item Env:\TWENTY49_PILOT_FLY
      $sw = [Diagnostics.Stopwatch]::StartNew()
      while (-not (Get-Process '2049 Pilot' -ErrorAction SilentlyContinue) -and $sw.Elapsed.TotalSeconds -lt 60) { Start-Sleep -Milliseconds 250 }
      $up = if (Get-Process '2049 Pilot' -ErrorAction SilentlyContinue) { "{0:N1} s" -f $sw.Elapsed.TotalSeconds } else { 'NEVER' }
      Start-Sleep -Seconds 5
      $p0 = (Saved).moves
      $pilot = Cpu-Of { Start-Sleep -Seconds 30 }
      $p1 = (Saved).moves
      [W]::Down($h, 0x1B, 0x01); Start-Sleep -Milliseconds 30; [W]::Up($h, 0x1B, 0x01); Start-Sleep -Seconds 2
      Note "pilot: its window up after $up; flying 30 s: $pilot% of the CPU (game + pilot), $($p1 - $p0) moves"
      $mem = MemMB
    }
    Close-Game $h; Start-Sleep -Seconds 3
    $left = @(Get-Process '2049 Pilot' -ErrorAction SilentlyContinue).Count
    $mei = @(Get-ChildItem $env:TEMP -Directory -Filter '_MEI*' -ErrorAction SilentlyContinue).Count
    Note "after closing: pilot processes left $left, _MEI folders left $mei"
    Get-Process '2049 Pilot' -ErrorAction SilentlyContinue | Stop-Process -Force
    $m1 = (Saved).moves
    $slow = @(Select-String -Path $tr -Pattern 'slow frame (\d+)' -AllMatches | ForEach-Object { [int]$_.Matches[0].Groups[1].Value })
    $worst = if ($slow.Count) { ($slow | Measure-Object -Maximum).Maximum } else { 0 }
    Note ("moves saved: {0} (keys 80{1}); slow frames (>40 ms): {2}, worst {3} ms; drawing quality now {4}; memory peak {5} MB" -f
      ($m1 - $m0), $(if ($build -eq 'B') { ' + pilot' } else { '' }), $slow.Count, $worst, (Quality), $mem)
  }
  Note "done"
} catch {
  Note ("ERROR: " + $_.Exception.Message + " @ " + $_.InvocationInfo.ScriptLineNumber)
}
