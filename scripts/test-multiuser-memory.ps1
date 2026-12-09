param(
    [Parameter(Mandatory = $true)] [string]$ApiUrl,
    [Parameter(Mandatory = $true)] [string]$AliceApiKey,
    [Parameter(Mandatory = $true)] [string]$BobApiKey
)

$ErrorActionPreference = "Stop"
$ApiUrl = $ApiUrl.TrimEnd("/")
$aliceHeaders = @{ Authorization = "Bearer $AliceApiKey" }
$bobHeaders = @{ Authorization = "Bearer $BobApiKey" }
$sessionId = "multiuser-smoke-$([guid]::NewGuid().ToString('N'))"
$marker = "MultiUserSmoke-$([guid]::NewGuid().ToString('N').Substring(0, 10))"
$memoryIds = @{ alice = $null; bob = $null }

function Invoke-AgentTurn {
    param([hashtable]$Headers, [string]$Message, [string]$SessionId)
    $body = @{ message = $Message; session_id = $SessionId } | ConvertTo-Json -Compress
    Invoke-RestMethod -Uri "$ApiUrl/agent/run" -Method Post -Headers $Headers `
        -ContentType "application/json; charset=utf-8" -Body $body
}

function Search-Preference {
    param([hashtable]$Headers, [string]$Query)
    $encodedQuery = [uri]::EscapeDataString($Query)
    Invoke-RestMethod -Uri "$ApiUrl/memory?query=$encodedQuery&memory_type=semantic" `
        -Method Get -Headers $Headers
}

function Remove-Preference {
    param([hashtable]$Headers, [string]$MemoryId)
    if (-not $MemoryId) { return }
    $body = @{ memory_id = $MemoryId } | ConvertTo-Json -Compress
    Invoke-RestMethod -Uri "$ApiUrl/memory" -Method Delete -Headers $Headers `
        -ContentType "application/json; charset=utf-8" -Body $body
}

try {
    $preference = "请记住我的长期图像风格偏好：$marker，低饱和绿色与柔和铜色边缘光。"
    $aliceTurn = Invoke-AgentTurn $aliceHeaders $preference $sessionId
    $bobTurn = Invoke-AgentTurn $bobHeaders $preference $sessionId
    if ($aliceTurn.status -ne "completed" -or $bobTurn.status -ne "completed") {
        throw "A preference write turn did not complete."
    }

    $aliceItems = @( (Search-Preference $aliceHeaders $marker).items )
    $bobItems = @( (Search-Preference $bobHeaders $marker).items )
    $aliceMatch = $aliceItems | Where-Object { $_.text.Contains($marker) } | Select-Object -First 1
    $bobMatch = $bobItems | Where-Object { $_.text.Contains($marker) } | Select-Object -First 1
    if (-not $aliceMatch -or -not $bobMatch) {
        throw "The preference was not found for both authenticated users."
    }
    $memoryIds.alice = [string]$aliceMatch.id
    $memoryIds.bob = [string]$bobMatch.id
    if ($memoryIds.alice -eq $memoryIds.bob) {
        throw "The same logical preference resolved to a shared memory ID."
    }

    $deleteBody = @{ memory_id = $memoryIds.alice } | ConvertTo-Json -Compress
    $crossDelete = Invoke-RestMethod -Uri "$ApiUrl/memory" -Method Delete `
        -Headers $bobHeaders -ContentType "application/json; charset=utf-8" -Body $deleteBody
    if ($crossDelete.deleted -ne 0) {
        throw "Bob deleted Alice's memory; expected deleted=0."
    }

    $spoofBody = @{
        name = "memory.search"
        arguments = @{ query = $marker; user_id = "alice" }
    } | ConvertTo-Json -Depth 5 -Compress
    $spoofRejected = $false
    try {
        $spoofResult = Invoke-RestMethod -Uri "$ApiUrl/tools/invoke" -Method Post `
            -Headers $bobHeaders -ContentType "application/json; charset=utf-8" -Body $spoofBody
        $spoofRejected = $spoofResult.status -eq "error"
    } catch {
        $statusCode = [int]$_.Exception.Response.StatusCode
        $spoofRejected = $statusCode -in @(400, 422)
    }
    if (-not $spoofRejected) {
        throw "A caller-supplied user_id was not rejected by the tool boundary."
    }

    $unauthRejected = $false
    try {
        Invoke-RestMethod -Uri "$ApiUrl/memory?query=$marker" -Method Get | Out-Null
    } catch {
        $unauthRejected = [int]$_.Exception.Response.StatusCode -eq 401
    }
    if (-not $unauthRejected) { throw "Unauthenticated memory search did not return 401." }

    Write-Output "PASS: owner-scoped preference IDs, cross-user delete, tool identity spoof, and unauthenticated search."
} finally {
    if (-not $memoryIds.alice) {
        try {
            $candidate = (Search-Preference $aliceHeaders $marker).items |
                Where-Object { $_.text.Contains($marker) } | Select-Object -First 1
            if ($candidate) { $memoryIds.alice = [string]$candidate.id }
        } catch { }
    }
    if (-not $memoryIds.bob) {
        try {
            $candidate = (Search-Preference $bobHeaders $marker).items |
                Where-Object { $_.text.Contains($marker) } | Select-Object -First 1
            if ($candidate) { $memoryIds.bob = [string]$candidate.id }
        } catch { }
    }
    Remove-Preference $aliceHeaders $memoryIds.alice | Out-Null
    Remove-Preference $bobHeaders $memoryIds.bob | Out-Null
}
