# Long-running, privacy-preserving header capture for GreenMANA (Windows, Wireshark installed).
# Run in an *Administrator* PowerShell on a PC connected to a SPAN/mirror port (or a TAP)
# that sees the campus traffic you are authorised to measure.
#
#   1) list interfaces:   & "C:\Program Files\Wireshark\dumpcap.exe" -D
#   2) start:             powershell -ExecutionPolicy Bypass -File tools\capture_campus.ps1 -Interface 3 -OutDir D:\captures
#   3) stop with Ctrl+C after >= 11 days (14 days recommended).
#
# Only the first 96 bytes of each packet are stored (headers, no payload) and a new file is
# started every hour; the ring buffer keeps at most 400 files (about 16 days).
param(
    [Parameter(Mandatory = $true)][string]$Interface,
    [string]$OutDir = "D:\captures",
    [int]$SnapLen = 96,
    [int]$FileSeconds = 3600,
    [int]$MaxFiles = 400
)
$dumpcap = "C:\Program Files\Wireshark\dumpcap.exe"
if (-not (Test-Path $dumpcap)) { throw "dumpcap not found: install Wireshark (winget install -e --id WiresharkFoundation.Wireshark)" }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$out = Join-Path $OutDir "campus.pcapng"
Write-Host "Capturing on interface $Interface -> $OutDir (snaplen $SnapLen, new file every $FileSeconds s). Ctrl+C to stop."
& $dumpcap -i $Interface -f "ip" -s $SnapLen -b "duration:$FileSeconds" -b "files:$MaxFiles" -w $out
