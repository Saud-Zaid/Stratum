param($Out)
# Every 2 s: the CPU seconds of each process and the processor load. Diagnosis only.
"time,name,pid,cpu" | Set-Content $Out
while ($true) {
  $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000
  $rows = Get-Process | Where-Object { $_.CPU -ne $null } | ForEach-Object { "$now,$($_.ProcessName),$($_.Id),$($_.CPU)" }
  $load = (Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
  Add-Content $Out ($rows + "$now,_LOAD,0,$load")
  Start-Sleep -Seconds 2
}
