# Offline self-test for set_hire_dates.ps1: a fake Microsoft 365 stands in for
# Invoke-MgGraphRequest, so nothing real is read or written.
#   powershell -ExecutionPolicy Bypass -File tools\test_set_hire_dates.ps1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'set_hire_dates.ps1') -CsvPath 'unused.csv'

$script:Fails = 0
function Check($label, $got, $want) {
    if ("$got" -eq "$want") { Write-Host "  PASS $label" }
    else { Write-Host "  FAIL $label  got=[$got] want=[$want]" -ForegroundColor Red; $script:Fails++ }
}

# ---- fake directory ----
$script:Users = @{
    'ana@mms.com'   = @{ id = 'id-ana'; displayName = 'Ana'; mail = 'ana@mms.com'; employeeHireDate = $null; onPremisesSyncEnabled = $false }
    'bo@mms.com'    = @{ id = 'id-bo'; displayName = 'Bo'; mail = 'bo@mms.com'; employeeHireDate = '2018-06-01T00:00:00Z'; onPremisesSyncEnabled = $false }
    'synced@mms.com' = @{ id = 'id-syn'; displayName = 'Sy'; mail = 'synced@mms.com'; employeeHireDate = $null; onPremisesSyncEnabled = $true }
    'kvanderberg@mms.com' = @{ id = 'id-kai'; displayName = 'Kai Van Der Berg'; mail = 'kvanderberg@mms.com'; employeeHireDate = $null; onPremisesSyncEnabled = $false }
    'rparks@mms.com'  = @{ id = 'id-bob'; displayName = 'Bob Parks'; mail = 'rparks@mms.com'; employeeHireDate = $null; onPremisesSyncEnabled = $false }
    'tostrander@mms.com'   = @{ id = 'id-tess'; displayName = 'Tess Ostrander'; mail = 'tostrander@mms.com'; employeeHireDate = $null; onPremisesSyncEnabled = $false }
}
$script:ByMailOnly = @{ 'alias@mms.com' = @{ id = 'id-alias'; displayName = 'Al'; mail = 'alias@mms.com'; employeeHireDate = $null; onPremisesSyncEnabled = $false } }
$script:Patches = @()
function Invoke-MgGraphRequest {
    param($Method, $Uri, $Body, $ContentType)
    if ($Method -eq 'PATCH') {
        if ($Uri -like '*id-syn') { throw 'Unable to update the specified properties for on-premises mastered Directory Sync objects' }
        $script:Patches += [pscustomobject]@{ Uri = $Uri; Body = ($Body | ConvertFrom-Json).employeeHireDate }
        return $null
    }
    if ($Uri -match 'users\?\$filter=(.+?)&') {
        $f = [uri]::UnescapeDataString($Matches[1]); $m = ([regex]::Match($f, "mail eq '(.+)'")).Groups[1].Value
        if ($script:ByMailOnly.ContainsKey($m)) { return @{ value = @($script:ByMailOnly[$m]) } }
        return @{ value = @() }
    }
    if ($Uri -match 'users/([^?]+)\?') {
        $e = [uri]::UnescapeDataString($Matches[1])
        if ($script:Users.ContainsKey($e)) { return $script:Users[$e] }
        throw 'Request_ResourceNotFound'
    }
    throw "unexpected call $Method $Uri"
}

Write-Host "`n=== dates ==="
Check 'ISO date kept'            (ConvertTo-HireDate '2019-03-15') '2019-03-15'
Check 'M/D/YYYY from payroll'    (ConvertTo-HireDate '3/15/2019')  '2019-03-15'
Check 'MM/DD/YYYY'               (ConvertTo-HireDate '03/05/2019') '2019-03-05'
Check 'junk rejected'            ([string]::IsNullOrEmpty((ConvertTo-HireDate 'soon'))) 'True'
Check 'Graph value -> calendar date' (Get-DatePart '2019-03-15T00:00:00Z') '2019-03-15'

$rows = @(
    [pscustomobject]@{ Email = 'ana@mms.com'; HireDate = '3/15/2019' },
    [pscustomobject]@{ Email = 'bo@mms.com'; HireDate = '2018-06-01' },
    [pscustomobject]@{ Email = 'ghost@mms.com'; HireDate = '2020-01-01' },
    [pscustomobject]@{ Email = 'alias@mms.com'; HireDate = '2021-11-20' },
    [pscustomobject]@{ Email = 'future@mms.com'; HireDate = '2099-01-01' },
    [pscustomobject]@{ Email = 'bad@mms.com'; HireDate = 'last spring' },
    [pscustomobject]@{ Email = 'synced@mms.com'; HireDate = '2015-02-02' },
    [pscustomobject]@{ Email = ''; HireDate = '' },
    [pscustomobject]@{ Name = 'VAN DER BERG, KAI R'; Email = 'kvanderberg@mms.com'; HireDate = '2017-04-03' },
    [pscustomobject]@{ Name = 'PARKS, ROBERT T'; Email = 'rparks@mms.com'; HireDate = '2012-08-13' },
    [pscustomobject]@{ Name = 'PARKS, ROBERT T'; Email = 'tostrander@mms.com'; HireDate = '2012-08-13' }
)

Write-Host "`n=== preview changes nothing ==="
$r = @(Invoke-HireDateLoad -rows $rows)
$res = @{}; $r | ForEach-Object { $res[$_.Email] = $_.Result }
Check 'new hire date -> WOULD SET'      $res['ana@mms.com']    'WOULD SET (preview)'
Check 'same date -> already set'        $res['bo@mms.com']     'already set'
Check 'unknown person -> NOT FOUND'     $res['ghost@mms.com']  'NOT FOUND in Microsoft 365'
Check 'found by mailbox address'        $res['alias@mms.com']  'WOULD SET (preview)'
Check 'future date skipped'             $res['future@mms.com'] 'SKIPPED - date is in the future'
Check 'bad date skipped'                $res['bad@mms.com']    'SKIPPED - date not recognised (use YYYY-MM-DD)'
Check 'blank row ignored'               $r.Count 10
Check 'Name matches (multi-word surname, legal first name)' $res['kvanderberg@mms.com'] 'WOULD SET (preview)'
Check '...and shows the Microsoft 365 name' (($r | Where-Object Email -eq 'kvanderberg@mms.com').M365Name) 'Kai Van Der Berg'
Check 'nickname in M365 still matches on surname' $res['rparks@mms.com'] 'WOULD SET (preview)'
Check 'email belongs to someone else -> CHECK' ($res['tostrander@mms.com'] -like 'CHECK*') 'True'
Check 'Surname helper: "First Last" form too' (Test-SameSurname 'Nora Van Den Heuvel' 'Nora Van Den Heuvel') 'True'
Check 'NO writes in preview'            $script:Patches.Count 0

Write-Host "`n=== -Apply writes exactly the new dates ==="
$r = @(Invoke-HireDateLoad -rows $rows -Apply)
$res = @{}; $r | ForEach-Object { $res[$_.Email] = $_.Result }
Check 'ana set'                          $res['ana@mms.com'] 'SET'
Check 'written as the calendar date, UTC midnight' (($script:Patches | Where-Object Uri -like '*id-ana').Body) '2019-03-15T00:00:00Z'
Check 'alias set via its user id'        (($script:Patches | Where-Object Uri -like '*id-alias').Body) '2021-11-20T00:00:00Z'
Check 'unchanged person not re-written'  (@($script:Patches | Where-Object Uri -like '*id-bo').Count) 0
Check 'synced account reported, not hidden' ($res['synced@mms.com'] -like 'FAILED - account is synced from on-premises*') 'True'
Check 'mismatched name is NOT written, even with -Apply' (@($script:Patches | Where-Object Uri -like '*id-tess').Count) 0
Check '...and stays marked CHECK'        ($res['tostrander@mms.com'] -like 'CHECK*') 'True'
Check 'exactly 4 writes'                 $script:Patches.Count 4

Write-Host ''
if ($script:Fails) { Write-Host "$script:Fails FAILED" -ForegroundColor Red; exit 1 } else { Write-Host 'ALL HIRE-DATE SCRIPT CHECKS PASSED' }
