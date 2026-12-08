param([int]$Port=55432)
$ErrorActionPreference='Stop'
$taskRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$bin=Join-Path $taskRoot '.tools\pg-runtime\node_modules\@embedded-postgres\windows-x64\native\bin'
if (-not (Test-Path -LiteralPath (Join-Path $bin 'postgres.exe'))) {
  throw 'Install the documented pinned local PostgreSQL binary package first.'
}
$clusterRoot=Join-Path $taskRoot ('.tools\postgres-tests\'+[guid]::NewGuid().ToString('N'))
$cluster=Join-Path $clusterRoot 'data'
New-Item -ItemType Directory -Force -Path $clusterRoot | Out-Null
$env:PYTHONPATH=(Join-Path $taskRoot 'src')+';'+(Join-Path $taskRoot 'tests')
$init=Start-Process -FilePath (Join-Path $bin 'initdb.exe') -ArgumentList @('-D',"`"$cluster`"",'-U','postgres','-A','trust','--encoding=UTF8','--locale=C') -Wait -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $clusterRoot 'init.log') -RedirectStandardError (Join-Path $clusterRoot 'init.err')
if ($init.ExitCode -ne 0) { throw 'Disposable PostgreSQL initialization failed; see the local init logs.' }
$started=$false
$previousTestUrl=$env:TEST_DATABASE_URL
$testExit=1
try {
  # Do not invoke pg_ctl start through a PowerShell pipeline: on Windows it can
  # wait for descendants. Launch the server explicitly, hidden, without -Wait.
  $server=Start-Process -FilePath (Join-Path $bin 'postgres.exe') -ArgumentList @('-D',"`"$cluster`"",'-h','127.0.0.1','-p',"$Port") -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $clusterRoot 'server.out') -RedirectStandardError (Join-Path $clusterRoot 'server.log')
  $started=$true
  # An explicit, loopback-only test URL with no password. Never print its value.
  # Regular unit discovery does not infer this URL or create any test server.
  $databaseName='inventory_stage2_'+[guid]::NewGuid().ToString('N')
  $env:TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:$Port/$databaseName"
  & (Join-Path $taskRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'run_tests.py') --create-local-empty-database
  $testExit=$LASTEXITCODE
} finally {
  $env:TEST_DATABASE_URL=$previousTestUrl
  if ($started) {
    $stop=Start-Process -FilePath (Join-Path $bin 'pg_ctl.exe') -ArgumentList @('-D',"`"$cluster`"",'-w','-t','30','-m','fast','stop') -Wait -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $clusterRoot 'stop.log') -RedirectStandardError (Join-Path $clusterRoot 'stop.err')
  }
}
exit $testExit
