$ErrorActionPreference = 'Stop'
$directory = Join-Path $PSScriptRoot 'data/ngo'
$utf8 = [System.Text.UTF8Encoding]::new($false)

function Split-Tags([string]$Value) {
    $Value -split ',' | ForEach-Object { $_.Trim() } |
        Where-Object { $_ } | Select-Object -Unique
}

function Get-WebUrl([string]$Value) {
    $Value = $Value.Trim()
    if (!$Value -or $Value -match '\s') { return }
    if ($Value -notmatch '^[a-z][a-z0-9+.-]*:') { $Value = "https://$Value" }
    $url = $null
    if ([uri]::TryCreate($Value, [UriKind]::Absolute, [ref]$url) -and
        $url.Scheme -in @('http', 'https') -and !$url.UserInfo -and
        $url.HostNameType -eq [UriHostNameType]::Dns -and $url.Host.Contains('.') -and
        !$url.Host.EndsWith('.oorg')) {
        $url.AbsoluteUri
    }
}

$participation = Get-Content (Join-Path $directory 'participation.json') -Encoding UTF8 -Raw |
    ConvertFrom-Json
$rows = Import-Csv -LiteralPath (Join-Path $directory 'source.csv') -Encoding UTF8
$entries = @(foreach ($row in $rows) {
    $name = ([string]$row.'단체명').Trim()
    if (!$name) { continue }
    $website = Get-WebUrl $row.'홈페이지'
    $official = $participation.PSObject.Properties[$name]
    $participationUrl = if ($official) { Get-WebUrl $official.Value.url }
    [ordered]@{
        name = $name
        fields = @(Split-Tags $row.'사업영역')
        regions = @(Split-Tags $row.'사업지역-해외')
        office = ([string]$row.'지역').Trim()
        address = ([string]$row.'주소').Trim()
        website = [string]$website
        introduction = ([string]$row.'소개').Trim()
        participation = [string]$participationUrl
    }
})
$json = ConvertTo-Json -InputObject $entries -Depth 4
[IO.File]::WriteAllText((Join-Path $directory 'directory.json'), ($json -replace "`r`n", "`n") + "`n", $utf8)
Write-Output "NGO directory updated ($($entries.Count) entries)."
