param(
    [string]$ApiUrl = "http://127.0.0.1:8000",
    [string]$Workflow = "",
    [string]$SessionId = "",
    [string]$ApiKey = $env:IMGGEN_API_KEY,
    [string]$Profile = "",
    [switch]$Local
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Net.Http
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ApiUrl = $ApiUrl.TrimEnd("/")
if ($Local) { $ApiKey = "" }
$legacySessionFile = Join-Path $PSScriptRoot ".chat-session-id"
if ([string]::IsNullOrWhiteSpace($Profile)) {
    if ([string]::IsNullOrWhiteSpace($ApiKey)) {
        $Profile = "local"
    } else {
        $sha256 = [System.Security.Cryptography.SHA256]::Create()
        try {
            $digest = $sha256.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($ApiKey))
            $Profile = "key-" + [System.BitConverter]::ToString($digest).Replace("-", "").Substring(0, 16).ToLowerInvariant()
        } finally {
            $sha256.Dispose()
        }
    }
}
if ($Profile -notmatch "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$") {
    throw "Profile must contain 1-64 letters, numbers, dots, underscores, or hyphens."
}
$sessionDirectory = Join-Path $PSScriptRoot "data\client-sessions"
New-Item -ItemType Directory -Force -Path $sessionDirectory | Out-Null
$sessionFile = Join-Path $sessionDirectory "$Profile.txt"
if (-not $SessionId) {
    if (Test-Path -LiteralPath $sessionFile -PathType Leaf) {
        $SessionId = (Get-Content -LiteralPath $sessionFile -Raw).Trim()
    } elseif ($Profile -eq "local" -and (Test-Path -LiteralPath $legacySessionFile -PathType Leaf)) {
        $SessionId = (Get-Content -LiteralPath $legacySessionFile -Raw).Trim()
    }
    if (-not $SessionId) {
        $SessionId = "terminal-" + [guid]::NewGuid().ToString("N")
    }
}
$sessionId = $SessionId
Set-Content -LiteralPath $sessionFile -Value $sessionId -Encoding ascii
$apiHeaders = @{}
if (-not [string]::IsNullOrWhiteSpace($ApiKey)) {
    $apiHeaders.Authorization = "Bearer $ApiKey"
}
$images = [System.Collections.Generic.List[string]]::new()
$lastResult = $null

function Show-AgentPlan {
    param($Plan, $PlanReview, $PlannerError)

    Write-Host "`nReviewed plan:" -ForegroundColor Cyan
    [pscustomobject]@{
        Intent = $Plan.intent
        IntentClassifier = $Plan.intent_classifier
        Workflow = if ($Plan.intent -in @("text_to_image", "image_edit", "image_prompt", "workflow_check")) {
            $Plan.workflow
        } else {
            "(not applicable)"
        }
        Planner = $Plan.planner
        Seed = $Plan.seed
        InputImages = ($Plan.input_images -join ", ")
        ToolCalls = (($Plan.tool_calls | ForEach-Object { $_.name }) -join " -> ")
        Review = $PlanReview.status
    } | Format-List | Out-Host
    if ($PlannerError) {
        Write-Host ("Planner fallback detail: {0}" -f $PlannerError) -ForegroundColor Yellow
    }
    if ($Plan.prompt) {
        Write-Host "Positive prompt:" -ForegroundColor Green
        Write-Host $Plan.prompt
        Write-Host "Negative prompt:" -ForegroundColor Yellow
        if ($Plan.negative_prompt) { Write-Host $Plan.negative_prompt } else { Write-Host "(empty)" }
    }
    if ($Plan.response) { Write-Host ("Planned response: {0}" -f $Plan.response) }
}

function Write-AgentStreamEvent {
    param($StreamEvent)

    switch ($StreamEvent.event) {
        "progress" {
            $labels = @{
                request_received = "Request received"
                classify_intent = "Classifying intent"
                retrieve_context = "Retrieving relevant context"
                plan_task = "Planning and rewriting prompts"
                review_task = "Reviewing the plan"
                approval_gate = "Waiting for prompt approval"
                call_comfyui = "Executing planned tool calls"
                analyze_output = "Analyzing generated image"
                reflect_output = "Reviewing whether a correction is needed"
            }
            $label = if ($labels.ContainsKey([string]$StreamEvent.stage)) {
                $labels[[string]$StreamEvent.stage]
            } else {
                [string]$StreamEvent.stage
            }
            if ($StreamEvent.phase -eq "started") {
                Write-Host ("... {0}" -f $label) -ForegroundColor DarkCyan
            }
        }
        "plan" {
            Show-AgentPlan `
                -Plan $StreamEvent.plan `
                -PlanReview $StreamEvent.plan_review `
                -PlannerError $StreamEvent.planner_error
        }
        "error" {
            Write-Host ("Agent stream failed: {0}" -f $StreamEvent.detail) -ForegroundColor Red
        }
    }
}

function Invoke-AgentEventStream {
    param(
        [Parameter(Mandatory)][string]$Uri,
        [Parameter(Mandatory)][string]$Json,
        [int]$TimeoutSec = 900,
        [string]$ApiKey = ""
    )

    $events = [System.Collections.Generic.List[object]]::new()
    $client = [System.Net.Http.HttpClient]::new()
    $client.Timeout = [TimeSpan]::FromSeconds($TimeoutSec + 10)
    $request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Post, $Uri)
    $request.Headers.Accept.Add(
        [System.Net.Http.Headers.MediaTypeWithQualityHeaderValue]::new("text/event-stream")
    )
    if (-not [string]::IsNullOrWhiteSpace($ApiKey)) {
        $request.Headers.Authorization = [System.Net.Http.Headers.AuthenticationHeaderValue]::new(
            "Bearer", $ApiKey
        )
    }
    $request.Content = [System.Net.Http.StringContent]::new(
        $Json,
        [System.Text.Encoding]::UTF8,
        "application/json"
    )
    $cancellation = [System.Threading.CancellationTokenSource]::new(
        [TimeSpan]::FromSeconds($TimeoutSec)
    )
    $reader = $null
    try {
        $response = $client.SendAsync(
            $request,
            [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead,
            $cancellation.Token
        ).GetAwaiter().GetResult()
        $response.EnsureSuccessStatusCode()
        $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        $reader = [System.IO.StreamReader]::new($stream, [System.Text.Encoding]::UTF8)
        $dataLines = [System.Collections.Generic.List[string]]::new()
        $eventName = "message"
        while (($line = $reader.ReadLine()) -ne $null) {
            if ($line.StartsWith("event:")) {
                $eventName = $line.Substring(6).Trim()
                continue
            }
            if ($line.StartsWith("data:")) {
                $dataLines.Add($line.Substring(5).TrimStart())
                continue
            }
            if ($line -ne "" -or $dataLines.Count -eq 0) { continue }

            $payload = ConvertFrom-Json -InputObject ($dataLines -join "`n")
            $payload | Add-Member -NotePropertyName event -NotePropertyValue $eventName -Force
            $events.Add($payload)
            Write-AgentStreamEvent -StreamEvent $payload
            $dataLines.Clear()
            $eventName = "message"
        }
        return $events.ToArray()
    } finally {
        if ($reader) { $reader.Dispose() }
        $request.Dispose()
        $client.Dispose()
        $cancellation.Dispose()
    }
}

function Get-AgentStreamResult {
    param([object[]]$Events)

    $results = @($Events | Where-Object { $_.event -eq "result" })
    if ($results.Count -gt 0) { return $results[-1] }

    $errors = @($Events | Where-Object { $_.event -eq "error" })
    if ($errors.Count -gt 0) { throw $errors[-1].detail }
    throw "Agent stream ended without a result."
}

function Show-AgentResult {
    param($Result)

    Write-Host ("`nAgent [{0}]: {1}" -f $Result.status, $Result.message)
    if ($Result.error) { Write-Host $Result.error -ForegroundColor Red }
    if ($Result.workflow_check.status) {
        Write-Host ("Workflow check [{0}]: {1}" -f `
            $Result.workflow_check.status, $Result.workflow_check.workflow) -ForegroundColor DarkGray
        foreach ($issue in $Result.workflow_check.issues) {
            Write-Host ("{0}: {1}" -f $issue.code, $issue.message) -ForegroundColor Yellow
        }
    }
    foreach ($call in $Result.tool_calls) {
        $callStatus = if ($call.status) { $call.status } else { "rejected" }
        Write-Host ("  Tool {0} [{1}]" -f $call.tool, $callStatus) -ForegroundColor DarkGray
        if ($call.status -eq "success" -and $call.data) {
            if ($call.data.workflows) {
                $call.data.workflows | ForEach-Object { Write-Host ("    {0}" -f $_) }
            }
            if ($call.data.items) {
                foreach ($item in $call.data.items) {
                    if ($item.memory_type) {
                        Write-Host ("    [{0}] {1} (score={2})" -f $item.memory_type, $item.text, $item.relevance_score)
                    } else {
                        Write-Host ("    [{0}] {1}" -f $item.source, $item.text)
                    }
                }
            }
        }
    }
    foreach ($url in $Result.output_images) {
        $outputUrl = if ($url.StartsWith('/')) { "$ApiUrl$url" } else { $url }
        $authNote = if ([string]::IsNullOrWhiteSpace($ApiKey)) {
            ""
        } else {
            " (Bearer authentication required)"
        }
        Write-Host ("Output{0}: {1}" -f $authNote, $outputUrl) -ForegroundColor Cyan
    }
    if ($Result.image_analysis.status) {
        Write-Host ("Image analysis: {0}" -f $Result.image_analysis.status)
        foreach ($item in $Result.image_analysis.images) {
            $review = $item.analysis
            $preservation = if ($null -eq $review.reference_preservation_score) {
                "n/a"
            } else {
                [string]$review.reference_preservation_score
            }
            Write-Host ("Prompt match: {0}/5; reference preservation: {1}; composition deviation: {2}" -f `
                $review.prompt_match_score, $preservation, $review.composition_deviation)
            Write-Host ("Anatomical anomaly: {0}" -f $review.anatomical_anomaly_detected)
            Write-Host $review.summary
            foreach ($issue in $review.anatomical_issues) {
                Write-Host ("  Anatomy issue: {0}" -f $issue) -ForegroundColor Yellow
            }
        }
    }
    foreach ($event in $Result.reflection_history) {
        Write-Host ("Reflection: {0}" -f $event.status)
        foreach ($reason in $event.trigger_reasons) { Write-Host ("  {0}" -f $reason) }
    }
}

try {
    $health = Invoke-RestMethod -Uri "$ApiUrl/health" -TimeoutSec 5
    if ($health.status -ne "ok") { throw "Agent health check failed." }
} catch {
    Write-Host "Agent API unavailable. Start services first." -ForegroundColor Red
    Write-Host $_.Exception.Message
    exit 1
}

Write-Host "ImgGen Agent terminal chat. Type /help for commands." -ForegroundColor Green
Write-Host "Enter a prompt to submit it. The session is reused between prompts."

while ($true) {
    try {
        $line = (Read-Host "You").Trim()
    } catch [System.Management.Automation.PipelineStoppedException] {
        Write-Host "Input cancelled. The chat session is still active." -ForegroundColor Yellow
        continue
    } catch {
        Write-Host ("Input failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        continue
    }
    if (-not $line) { continue }

    if ($line -match "^/exit$|^/quit$") { break }

    if ($line -eq "/help") {
        Write-Host "/image <path>   Add a reference image (up to 3)"
        Write-Host "/images         List reference images"
        Write-Host "/clear-images   Clear reference images"
        Write-Host "/workflows      List available workflow templates"
        Write-Host "/check-workflow [name]  Check ComfyUI nodes and models"
        Write-Host "/tools          List registered tools"
        Write-Host "/memory-search <text>  Search long-term memory"
        Write-Host "/memory-delete <id>   Delete one memory by id"
        Write-Host "/memory-organize   Preview and merge redundant semantic memories"
        Write-Host "/inspect        Show request diagnostics, image analysis, and reflection details"
        Write-Host "/new            Start a fresh session and clear images"
        Write-Host "/exit           Quit"
        continue
    }

    if ($line -eq "/images") {
        if ($images.Count -eq 0) {
            Write-Host "No reference images selected."
        } else {
            $images | ForEach-Object { Write-Host $_ }
        }
        continue
    }

    if ($line -eq "/clear-images") {
        $images.Clear()
        Write-Host "Reference images cleared."
        continue
    }

    if ($line -eq "/workflows") {
        try {
            $workflowList = Invoke-RestMethod -Uri "$ApiUrl/tools/workflows" -TimeoutSec 15
            $workflowList.workflows | ForEach-Object { Write-Host $_ }
        } catch {
            Write-Host ("Workflow listing failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        }
        continue
    }

    if ($line -eq "/tools") {
        try {
            $tools = Invoke-RestMethod -Uri "$ApiUrl/tools" -TimeoutSec 15
            $tools.tools | ForEach-Object { Write-Host ("{0}: {1}" -f $_.name, $_.description) }
        } catch {
            Write-Host ("Tool listing failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        }
        continue
    }

    if ($line -match "^/memory-search\s+(.+)$") {
        $query = $Matches[1].Trim()
        $toolBody = @{
            name = "memory.search"
            arguments = @{ query = $query; limit = 10 }
        } | ConvertTo-Json -Depth 8 -Compress
        try {
            $toolResult = Invoke-RestMethod `
                -Uri "$ApiUrl/tools/invoke" `
                -Method Post `
                -Headers $apiHeaders `
                -ContentType "application/json; charset=utf-8" `
                -Body ([System.Text.Encoding]::UTF8.GetBytes($toolBody)) `
                -TimeoutSec 30
            if ($toolResult.status -ne "success") { throw $toolResult.error.message }
            $memoryResult = $toolResult.data
            if ($memoryResult.items.Count -eq 0) {
                Write-Host "No matching memories."
            } else {
                foreach ($item in $memoryResult.items) {
                    Write-Host ("[{0}] {1} (score={2})" -f $item.memory_type, $item.text, $item.relevance_score)
                    Write-Host ("  id={0}; session={1}; kind={2}" -f $item.id, $item.session_id, $item.kind) -ForegroundColor DarkGray
                }
            }
        } catch {
            Write-Host ("Memory search failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        }
        continue
    }

    if ($line -eq "/memory-organize") {
        $organizeBody = @{
            confirmed = $false
            similarity_threshold = 0.94
        } | ConvertTo-Json -Depth 5 -Compress
        try {
            $preview = Invoke-RestMethod `
                -Uri "$ApiUrl/memory/organize" `
                -Method Post `
                -Headers $apiHeaders `
                -ContentType "application/json; charset=utf-8" `
                -Body ([System.Text.Encoding]::UTF8.GetBytes($organizeBody)) `
                -TimeoutSec 120
            Write-Host ("Scanned {0} semantic memories (similarity threshold={1})." -f `
                $preview.scanned, $preview.similarity_threshold)
            $groups = @($preview.groups)
            if ($groups.Count -eq 0) {
                Write-Host "No redundant semantic memory groups found."
                continue
            }
            foreach ($group in $groups) {
                Write-Host ("`nKeep {0}; similarity={1}" -f $group.keeper_id, $group.similarity) `
                    -ForegroundColor Cyan
                foreach ($item in $group.items) {
                    $label = if ($item.id -eq $group.keeper_id) { "KEEP" } else { "MERGE" }
                    Write-Host ("  [{0}] {1}: {2}" -f $label, $item.id, $item.text)
                }
            }
            $confirmation = Read-Host "Type CLEAN to merge these semantic-memory groups"
            if ($confirmation -cne "CLEAN") {
                Write-Host "Memory organization cancelled; no records were changed." -ForegroundColor Yellow
                continue
            }
            $applyBody = @{
                confirmed = $true
                similarity_threshold = $preview.similarity_threshold
            } | ConvertTo-Json -Depth 5 -Compress
            $organized = Invoke-RestMethod `
                -Uri "$ApiUrl/memory/organize" `
                -Method Post `
                -Headers $apiHeaders `
                -ContentType "application/json; charset=utf-8" `
                -Body ([System.Text.Encoding]::UTF8.GetBytes($applyBody)) `
                -TimeoutSec 900
            Write-Host ("Merged groups: {0}; removed redundant records: {1}" -f `
                $organized.merged_groups, $organized.removed_records) -ForegroundColor DarkCyan
        } catch {
            Write-Host ("Memory organization failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        }
        continue
    }

    if ($line -match "^/memory-delete\s+(.+)$") {
        $memoryId = $Matches[1].Trim()
        $confirmation = Read-Host ("Type DELETE to remove memory {0}" -f $memoryId)
        if ($confirmation -cne "DELETE") {
            Write-Host "Memory deletion cancelled." -ForegroundColor Yellow
            continue
        }
        $toolBody = @{
            name = "memory.delete"
            arguments = @{ memory_id = $memoryId; confirmed = $true }
        } | ConvertTo-Json -Depth 8 -Compress
        try {
            $toolResult = Invoke-RestMethod `
                -Uri "$ApiUrl/tools/invoke" `
                -Method Post `
                -Headers $apiHeaders `
                -ContentType "application/json; charset=utf-8" `
                -Body ([System.Text.Encoding]::UTF8.GetBytes($toolBody)) `
                -TimeoutSec 30
            if ($toolResult.status -ne "success") { throw $toolResult.error.message }
            Write-Host ("Deleted memories: {0}" -f $toolResult.data.deleted) -ForegroundColor DarkCyan
        } catch {
            Write-Host ("Memory delete failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        }
        continue
    }

    if ($line -match "^/check-workflow(?:\s+(.+))?$") {
        $workflowName = if ($Matches[1]) {
            $Matches[1].Trim()
        } elseif ($Workflow) {
            $Workflow
        } else {
            "image_edit_qwen_2509"
        }
        $imageCount = [Math]::Max(1, $images.Count)
        $escapedWorkflow = [uri]::EscapeDataString($workflowName)
        try {
            $check = Invoke-RestMethod `
                -Uri "$ApiUrl/tools/workflows/$escapedWorkflow/check?input_image_count=$imageCount" `
                -TimeoutSec 60
            Write-Host ("Workflow check [{0}]: {1}" -f $check.status, $check.workflow) -ForegroundColor DarkCyan
            Write-Host ("Nodes checked: {0}; models checked: {1}" -f $check.nodes_checked, $check.models_checked)
            foreach ($issue in $check.issues) {
                Write-Host ("{0}: {1}" -f $issue.code, $issue.message) -ForegroundColor Yellow
            }
        } catch {
            Write-Host ("Workflow check failed: {0}" -f $_.Exception.Message) -ForegroundColor Red
        }
        continue
    }

    if ($line -eq "/inspect") {
        if ($null -eq $lastResult) {
            Write-Host "No result is available in this chat process." -ForegroundColor Yellow
            Write-Host "Submit a prompt first, then run /inspect."
            continue
        }
        Write-Host "Request diagnostics:"
        if ($lastResult.diagnostics) {
            $lastResult.diagnostics | ConvertTo-Json -Depth 12 | Write-Host
        } else {
            [pscustomobject]@{
                request_id = $lastResult.request_id
                session_id = $lastResult.session_id
                status = $lastResult.status
                planner_error = $lastResult.planner_error
                error = $lastResult.error
                tool_calls = $lastResult.tool_calls
            } | ConvertTo-Json -Depth 12 | Write-Host
        }
        Write-Host "Latest image analysis:"
        if ($lastResult.image_analysis.images) {
            $lastResult.image_analysis.images | ForEach-Object {
                $_.analysis | Select-Object summary, anatomical_anomaly_detected, anatomical_issues, confidence |
                    Format-List | Out-Host
            }
        } else {
            $lastResult.image_analysis | ConvertTo-Json -Depth 12 | Write-Host
        }
        Write-Host "Reflection history:"
        if ($lastResult.reflection_history) {
            $lastResult.reflection_history | ConvertTo-Json -Depth 12 | Write-Host
        } else {
            Write-Host "[]"
        }
        continue
    }

    if ($line -eq "/new") {
        $sessionId = "terminal-" + [guid]::NewGuid().ToString("N")
        Set-Content -LiteralPath $sessionFile -Value $sessionId -Encoding ascii
        $images.Clear()
        Write-Host "Started a new session."
        continue
    }

    if ($line -match "^/image\s+(.+)$") {
        $path = $Matches[1].Trim()
        if ($path.StartsWith('"') -and $path.EndsWith('"')) {
            $path = $path.Substring(1, $path.Length - 2)
        }
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            Write-Host "Image file not found: $path" -ForegroundColor Red
            continue
        }
        if ($images.Count -ge 3) {
            Write-Host "A maximum of 3 reference images is supported." -ForegroundColor Yellow
            continue
        }

        $path = (Resolve-Path -LiteralPath $path).Path
        try {
            $imageBytes = [System.IO.File]::ReadAllBytes($path)
            $upload = Invoke-RestMethod `
                -Uri "$ApiUrl/assets" `
                -Method Post `
                -Headers $apiHeaders `
                -ContentType "application/octet-stream" `
                -Body $imageBytes `
                -TimeoutSec 60
            if (-not $images.Contains($upload.reference)) { $images.Add($upload.reference) }
            Write-Host "Added reference image: $path"
        } catch {
            $detail = if ($_.ErrorDetails.Message) { $_.ErrorDetails.Message } else { $_.Exception.Message }
            Write-Host ("Image upload failed: {0}" -f $detail) -ForegroundColor Red
        }
        continue
    }

    if ($line.StartsWith("/")) {
        Write-Host "Unknown command. Type /help." -ForegroundColor Yellow
        continue
    }

    $agentRequest = @{
        message = $line
        input_images = @($images.ToArray())
        session_id = $sessionId
        dry_run = $false
    }
    # Let the server choose a workflow from the classified intent unless the
    # caller explicitly supplied -Workflow as an override.
    if (-not [string]::IsNullOrWhiteSpace($Workflow)) {
        $agentRequest.workflow = $Workflow
    }
    $json = $agentRequest | ConvertTo-Json -Depth 10 -Compress

    try {
        Write-Host "Streaming the plan; image generation will wait for your approval." -ForegroundColor DarkCyan
        $events = Invoke-AgentEventStream `
            -Uri "$ApiUrl/agent/stream" -Json $json -TimeoutSec 900 -ApiKey $ApiKey
        $pending = @($events | Where-Object { $_.event -eq "awaiting_confirmation" }) | Select-Object -Last 1
        $result = Get-AgentStreamResult -Events $events

        if ($pending) {
            while ($true) {
                try {
                    $answer = (Read-Host "Execute this plan? [Y/N]").Trim().ToLowerInvariant()
                } catch [System.Management.Automation.PipelineStoppedException] {
                    Write-Host "Approval prompt interrupted; cancelling this generation." -ForegroundColor Yellow
                    $answer = "n"
                }
                if ($answer -in @("y", "yes")) {
                    $approved = $true
                    break
                }
                if ($answer -in @("n", "no")) {
                    $approved = $false
                    break
                }
                Write-Host "Enter Y to approve this plan or N to cancel." -ForegroundColor Yellow
            }

            $confirmationJson = @{
                session_id = $pending.session_id
                request_id = $pending.request_id
                approved = $approved
            } | ConvertTo-Json -Depth 5 -Compress
            $confirmEvents = Invoke-AgentEventStream `
                -Uri "$ApiUrl/agent/confirm" `
                -Json $confirmationJson `
                -TimeoutSec 900 `
                -ApiKey $ApiKey
            $result = Get-AgentStreamResult -Events $confirmEvents
        }

        $lastResult = $result
        Show-AgentResult -Result $result
        Write-Host ""
    } catch {
        if ($_.Exception -is [System.Management.Automation.PipelineStoppedException]) {
            Write-Host "Request cancelled. The chat session is still active." -ForegroundColor Yellow
            continue
        }
        $detail = if ($_.ErrorDetails.Message) { $_.ErrorDetails.Message } else { $_.Exception.Message }
        Write-Host ("Request failed: {0}" -f $detail) -ForegroundColor Red
    }
}

Write-Host "Terminal chat ended."
