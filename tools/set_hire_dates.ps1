<#
.SYNOPSIS
  Loads employee hire dates into Microsoft 365 (Entra ID) so the MMS Ordering
  Hub can give each employee their $75 work-anniversary credit automatically.

.DESCRIPTION
  Reads a CSV with two columns:
      Email,HireDate
      jsmith@mmsinconline.com,2019-03-15
  HireDate may be YYYY-MM-DD (preferred) or M/D/YYYY.

  By default this is a PREVIEW: it signs you in, looks up every person and shows
  what it WOULD set. Nothing changes until you run it again with -Apply.

  Run it as a Microsoft 365 admin (Global Administrator or User Administrator).
  The first time, Microsoft asks you to approve "Microsoft Graph Command Line
  Tools" reading/updating users; approve it (it's Microsoft's own tool).

.EXAMPLE
  .\set_hire_dates.ps1 -CsvPath .\hire_dates.csv            # preview, changes nothing
  .\set_hire_dates.ps1 -CsvPath .\hire_dates.csv -Apply     # writes the dates

.NOTES
  The hire-date CSV is personal data: keep it out of the code repository (the
  repo's .gitignore already ignores hire_dates*.csv) and delete it when done.
#>
param(
    [Parameter(Mandatory = $true)][string]$CsvPath,
    [switch]$Apply
)
$ErrorActionPreference = 'Stop'

# ---------- pure helpers (no Microsoft calls) ----------
function ConvertTo-HireDate([string]$raw) {
    # Returns 'yyyy-MM-dd' or $null. Calendar date only: no time zones involved.
    $raw = ("" + $raw).Trim()
    $formats = 'yyyy-MM-dd', 'M/d/yyyy', 'MM/dd/yyyy', 'M/d/yy', 'yyyy/MM/dd', 'M-d-yyyy'
    foreach ($f in $formats) {
        $parsed = [datetime]::MinValue
        if ([datetime]::TryParseExact($raw, $f, [Globalization.CultureInfo]::InvariantCulture,
                [Globalization.DateTimeStyles]::None, [ref]$parsed)) {
            return $parsed.ToString('yyyy-MM-dd')
        }
    }
    return $null
}

function Get-DatePart($value) {
    # Graph returns employeeHireDate as "2019-03-15T00:00:00Z"; keep the calendar date as stored.
    if (-not $value) { return '' }
    $s = "" + $value
    if ($s -match '^\d{4}-\d{2}-\d{2}') { return $s.Substring(0, 10) }
    return ([datetime]$value).ToUniversalTime().ToString('yyyy-MM-dd')
}

function Find-MmsUser([string]$email) {
    $sel = 'id,displayName,mail,employeeHireDate,onPremisesSyncEnabled'
    try {
        return Invoke-MgGraphRequest -Method GET -Uri ("v1.0/users/{0}?`$select={1}" -f [uri]::EscapeDataString($email), $sel)
    } catch { }
    # The email isn't the sign-in name: match on the mailbox address instead.
    $f = [uri]::EscapeDataString("mail eq '" + $email.Replace("'", "''") + "'")
    $r = Invoke-MgGraphRequest -Method GET -Uri ("v1.0/users?`$filter={0}&`$select={1}" -f $f, $sel)
    if ($r.value -and $r.value.Count -gt 0) { return $r.value[0] }
    return $null
}

function Invoke-HireDateLoad([object[]]$rows, [switch]$Apply) {
    $today = (Get-Date).ToString('yyyy-MM-dd')
    foreach ($r in $rows) {
        $email = ("" + $r.Email).Trim()
        if (-not $email) { continue }
        $iso = ConvertTo-HireDate $r.HireDate
        if (-not $iso) {
            [pscustomobject]@{ Email = $email; HireDate = $r.HireDate; Was = ''; Result = 'SKIPPED - date not recognised (use YYYY-MM-DD)' }; continue
        }
        if ($iso -gt $today) {
            [pscustomobject]@{ Email = $email; HireDate = $iso; Was = ''; Result = 'SKIPPED - date is in the future' }; continue
        }
        $u = Find-MmsUser $email
        if (-not $u) {
            [pscustomobject]@{ Email = $email; HireDate = $iso; Was = ''; Result = 'NOT FOUND in Microsoft 365' }; continue
        }
        $was = Get-DatePart $u.employeeHireDate
        if ($was -eq $iso) {
            [pscustomobject]@{ Email = $email; HireDate = $iso; Was = $was; Result = 'already set' }; continue
        }
        if (-not $Apply) {
            [pscustomobject]@{ Email = $email; HireDate = $iso; Was = $was; Result = 'WOULD SET (preview)' }; continue
        }
        try {
            $body = @{ employeeHireDate = ($iso + 'T00:00:00Z') } | ConvertTo-Json
            Invoke-MgGraphRequest -Method PATCH -Uri ("v1.0/users/{0}" -f $u.id) -Body $body -ContentType 'application/json' | Out-Null
            [pscustomobject]@{ Email = $email; HireDate = $iso; Was = $was; Result = 'SET' }
        } catch {
            $why = $_.Exception.Message
            if ($u.onPremisesSyncEnabled) { $why = 'account is synced from on-premises Active Directory: ' + $why }
            [pscustomobject]@{ Email = $email; HireDate = $iso; Was = $was; Result = 'FAILED - ' + $why }
        }
    }
}

# ---------- run ----------
if ($MyInvocation.InvocationName -ne '.') {          # (skipped when dot-sourced by the self-test)
    if (-not (Test-Path $CsvPath)) { throw "CSV not found: $CsvPath" }
    $rows = @(Import-Csv -Path $CsvPath)
    if (-not $rows.Count -or -not ($rows[0].PSObject.Properties.Name -contains 'Email') -or
        -not ($rows[0].PSObject.Properties.Name -contains 'HireDate')) {
        throw "The CSV needs a header row with exactly these two columns: Email,HireDate"
    }
    if (-not (Get-Module -ListAvailable -Name Microsoft.Graph.Authentication)) {
        Write-Host 'Installing the Microsoft Graph PowerShell module for your account (one time)...'
        Install-Module Microsoft.Graph.Authentication -Scope CurrentUser -Force -AllowClobber
    }
    Import-Module Microsoft.Graph.Authentication
    $scope = if ($Apply) { 'User.ReadWrite.All' } else { 'User.Read.All' }
    Connect-MgGraph -Scopes $scope -NoWelcome

    $results = @(Invoke-HireDateLoad -rows $rows -Apply:$Apply)
    $results | Format-Table -AutoSize -Wrap
    $results | Group-Object { ($_.Result -split ' ')[0] } | ForEach-Object { '{0,-10} {1}' -f $_.Name, $_.Count }
    if (-not $Apply) {
        Write-Host ''
        Write-Host 'PREVIEW ONLY - nothing was changed. If the list looks right, run again with -Apply.' -ForegroundColor Yellow
    }
    Disconnect-MgGraph | Out-Null
}
