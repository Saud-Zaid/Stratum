# Before a timing round: let the fresh machine finish its own updates, then wait for quiet. No setting is changed.
$start = Get-Date
Update-MpSignature -ErrorAction SilentlyContinue   # brings the pending Defender definition update forward
$names = 'TiWorker', 'TrustedInstaller', 'MsMpEng', 'MpSigStub', 'UpdatePlatform*', 'svchost', 'mscorsvw'
function busy { (Get-Process -Name $names -ErrorAction SilentlyContinue | Measure-Object CPU -Sum).Sum }
$quiet = 0
$last = busy
while ($quiet -lt 120 -and ((Get-Date) - $start).TotalSeconds -lt 900) {
  Start-Sleep -Seconds 5
  $now = busy
  if (($now - $last) / 5 -lt 0.10) { $quiet += 5 } else { $quiet = 0 }
  $last = $now
}
"waited $([int]((Get-Date) - $start).TotalSeconds) s, quiet for $quiet s"
