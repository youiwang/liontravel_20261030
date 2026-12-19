# Part B：在 Docker 內跑 tests/（Windows PowerShell）
#   .\run_tests.ps1                 跑全部測試
#   .\run_tests.ps1 tests/test_example.py -q
param([Parameter(ValueFromRemainingArguments = $true)] $PytestArgs)
$ErrorActionPreference = "Stop"
if (-not (docker image inspect lion-partb 2>$null)) { docker build -t lion-partb . }
if (-not $PytestArgs) { $PytestArgs = @("tests", "-q") }
docker run --rm -v "${PWD}:/work" -w /work lion-partb pytest -p no:cacheprovider @PytestArgs
