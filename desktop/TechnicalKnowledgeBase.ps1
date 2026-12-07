[CmdletBinding()]
param(
    [string] $KnowledgeBase,
    [string] $DesktopRoot = $PSScriptRoot,
    [string] $AppRoot = $DesktopRoot,
    [ValidateSet('en', 'fr')] [string] $Language = 'en',
    [string] $SettingsFile,
    [string] $SmokeImport,
    [string] $SmokeQuery,
    [string] $SmokeResult
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase, System.Net.Http, System.Windows.Forms
if ($PSVersionTable.PSEdition -ne 'Desktop' -or $PSVersionTable.PSVersion.Major -ne 5 -or
    [Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') {
    throw 'Use Launch.cmd with Windows PowerShell 5.1 in STA mode.'
}
Add-Type -Path (Join-Path $DesktopRoot 'DesktopBridge.cs') -ReferencedAssemblies System.Net.Http, System
[Windows.Media.RenderOptions]::ProcessRenderMode = 'SoftwareOnly'
$appHome = Join-Path $env:LOCALAPPDATA 'TechnicalKnowledgeBase'
$null = New-Item -ItemType Directory -Path $appHome -Force
if (!$SettingsFile) { $SettingsFile = Join-Path $appHome 'desktop.json' }
$settings = @{ language = $Language; threads = 2; background = $true; port = 0; generator = 'qwen3-06b-q4';
    encoder = 'granite-embedding-107m-multilingual'; server = ''; modelPath = '' }
if (Test-Path -LiteralPath $SettingsFile) {
    try {
        $prior = Get-Content -LiteralPath $SettingsFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($name in @($settings.Keys)) { if ($prior.PSObject.Properties[$name]) { $settings[$name] = $prior.$name } }
    } catch { Write-Verbose $_ }
}
if ($PSBoundParameters.ContainsKey('Language')) { $settings.language = $Language }
$script:uiLanguage = $settings.language
$script:lanToken = ''
$script:basePath = $KnowledgeBase
$script:source = $null
$script:client = $null
$script:backend = $null
$script:startup = $null
$script:active = $null
$script:generation = $null
$script:importJob = $null
$script:importPolling = $false
$script:remote = $false
$script:closed = $false
$script:currentResponse = $null
$script:lastHealth = $null
$script:retrievalTouched = $false
$script:lastPoll = [datetime]::MinValue
$script:smokeStarted = $false
$script:t = Get-Content -LiteralPath (Join-Path $DesktopRoot 'strings.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$script:work = New-Object 'System.Collections.Generic.List[object]'

$reader = [Xml.XmlReader]::Create((Join-Path $DesktopRoot 'Main.xaml'))
try { $script:window = [Windows.Markup.XamlReader]::Load($reader) } finally { $reader.Dispose() }
$script:controls = @{}
foreach ($name in @('Brand','ActiveLibrary','Library','Import','Notes','Settings','Language','QueryLabel','Query','RetrievalLabel','Retrieval','AnswerLabel',
    'AnswerMode','Search','Cancel','Example','Filters','CollectionLabel','Collection','EquipmentLabel','Equipment','TypeLabel','DocumentType',
    'SourceLangLabel','SourceLanguage','SinceLabel','Since','UntilLabel','Until','RevisionLabel','Revision','Archived','ResultsLabel','ResultCount',
    'Results','Details','AnswerTab','AnswerHeading','AnswerText','Warning','EvidenceTab','Original','Preview','EvidenceMeta','EvidenceText','PageImage',
    'AdvancedTab','Report','Raw','Status','Progress')) { $controls[$name] = $window.FindName($name) }

function L([string] $key) { $t.PSObject.Properties[$script:uiLanguage].Value.PSObject.Properties[$key].Value }
function Status([string] $value) { $controls.Status.Text = $value }
function Save-Settings { $settings | ConvertTo-Json | Set-Content -LiteralPath $SettingsFile -Encoding UTF8 }

function Combo-Value($combo) {
    if ($null -ne $combo.SelectedItem) { return $combo.SelectedItem.Tag }
    return ''
}

function Combo-Items($combo, $entries, [string] $desired) {
    $combo.Items.Clear()
    foreach ($entry in $entries) {
        $item = New-Object Windows.Controls.ComboBoxItem
        $item.Content = [string] $entry[0]
        $item.Tag = [string] $entry[1]
        $null = $combo.Items.Add($item)
        if ($item.Tag -ceq $desired) { $combo.SelectedItem = $item }
    }
    if ($combo.SelectedIndex -lt 0 -and $combo.Items.Count) { $combo.SelectedIndex = 0 }
}

function Translate {
    $controls.Brand.Text = L brand
    $window.Title = L brand
    foreach ($mapping in @{
        Library='library'; Import='import'; Notes='notes'; Settings='settings'; Search='search'; Cancel='cancel'; Example='example';
        Archived='archived'; Original='original'; Preview='preview'; Report='report'
    }.GetEnumerator()) { $controls[$mapping.Key].Content = L $mapping.Value }
    foreach ($mapping in @{
        QueryLabel='query'; RetrievalLabel='retrieval'; AnswerLabel='answerMode'; CollectionLabel='collection'; EquipmentLabel='equipment';
        TypeLabel='type'; SourceLangLabel='sourceLanguage'; SinceLabel='since'; UntilLabel='until'; RevisionLabel='revision'; ResultsLabel='sources'
    }.GetEnumerator()) { $controls[$mapping.Key].Text = L $mapping.Value }
    $controls.Filters.Header = L filters
    $controls.AnswerTab.Header = L answer
    $controls.EvidenceTab.Header = L evidence
    $controls.AdvancedTab.Header = L advanced
    $controls.Language.Content = if ($script:uiLanguage -eq 'en') { 'FR' } else { 'EN' }
    [Windows.Automation.AutomationProperties]::SetName($controls.Query, (L query))
    [Windows.Automation.AutomationProperties]::SetName($controls.Retrieval, (L retrieval))
    [Windows.Automation.AutomationProperties]::SetName($controls.AnswerMode, (L answerMode))
    [Windows.Automation.AutomationProperties]::SetName($controls.AnswerText, (L answer))
    if ($script:currentResponse) { $controls.AnswerHeading.Text = L $script:currentResponse.answer.kind }
    $retrieval = Combo-Value $controls.Retrieval
    if (!$retrieval) { $retrieval = 'bm25' }
    $answerMode = Combo-Value $controls.AnswerMode
    if (!$answerMode) { $answerMode = 'extractive' }
    Combo-Items $controls.Retrieval @(@((L hybrid),'hybrid'), @((L bm25),'bm25'), @((L vector),'vector')) $retrieval
    Combo-Items $controls.AnswerMode @(@((L extractive),'extractive'), @((L facts),'facts'), @((L summary),'summary'),
        @((L 'document-summary'),'document-summary'), @((L generate),'generate'), @((L sources),'sources')) $answerMode
    Combo-Items $controls.DocumentType @(@((L all),''), @('PDF','pdf'), @('DOCX','docx'), @('XLSX','xlsx'), @('CSV','csv'),
        @('TXT','txt'), @('Markdown','md'), @('HTML','html'), @('Note','note'), @('PNG','png')) (Combo-Value $controls.DocumentType)
    Combo-Items $controls.SourceLanguage @(@((L all),''), @('English','en'), @('Français','fr'), @('English / Français','mul')) (Combo-Value $controls.SourceLanguage)
    if ($controls.Collection.Items.Count -eq 0) { Combo-Items $controls.Collection @(,@((L all),'')) '' }
    if (!$script:currentResponse) { $controls.ResultCount.Text = L landing }
}

function Token {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes)).Replace('-', '')
}

function Api([string] $method, [string] $path, $payload, [scriptblock] $callback, $data, $cancellation, [switch] $Bytes, [int] $Seconds = 45) {
    if (!$script:client) { Status (L starting); return }
    if (!$cancellation) { $cancellation = New-Object Threading.CancellationTokenSource; $owns = $true } else { $owns = $false }
    $cancellation.CancelAfter([TimeSpan]::FromSeconds($Seconds))
    $json = if ($null -eq $payload) { $null } else { $payload | ConvertTo-Json -Depth 12 -Compress }
    $task = [TechnicalKnowledgeBase.DesktopBridge]::Send($script:client, $method, $path, $json, $cancellation.Token)
    $script:work.Add([pscustomobject] @{ Task=$task; Callback=$callback; Data=$data; Cancellation=$cancellation; Bytes=[bool]$Bytes; Owns=$owns })
}

function Show-Error($error) {
    if ($error) { Status $error.GetBaseException().Message }
}

function Refresh-Collections {
    Api GET 'collections' $null {
        param($result,$ignored,$error)
        if ($error) { Show-Error $error; return }
        $entries = @(,@((L all),''))
        foreach ($collection in @($result)) { if ($collection) { $entries += ,@($collection,$collection) } }
        Combo-Items $controls.Collection $entries (Combo-Value $controls.Collection)
    }
}

function Check-Health {
    Api GET 'health' $null {
        param($result,$ignored,$error)
        if ($error) { Show-Error $error; return }
        if ($null -eq $script:lastHealth -and !$script:retrievalTouched -and $result.embeddings.installed) {
            foreach ($item in $controls.Retrieval.Items) {
                if ($item.Tag -eq 'hybrid') { $controls.Retrieval.SelectedItem = $item; break }
            }
        }
        $script:lastHealth = $result
        if ($script:remote) { $controls.ActiveLibrary.Text = $settings.server }
        else { $controls.ActiveLibrary.Text = Split-Path -Leaf $script:basePath; $controls.ActiveLibrary.ToolTip = $script:basePath }
        if (!$script:active -and !$script:importJob -and !$script:generation) {
            if ($result.embeddings.installed -and $result.embeddings.indexed -lt $result.embeddings.required) {
                Status ("{0} · {1}/{2}" -f (L ready), $result.embeddings.indexed, $result.embeddings.required)
            } elseif ($controls.Status.Text -eq (L starting)) { Status (L ready) }
        }
        if ($SmokeImport -and $SmokeQuery -and $SmokeResult -and !$script:smokeStarted -and !$script:remote) {
            $script:smokeStarted = $true
            Start-Import @([IO.Path]::GetFullPath($SmokeImport)) $false
        }
    }
}

function Stop-Backend {
    if ($script:active) { $script:active.Cancel(); $script:active = $null }
    if ($script:generation) { $script:generation.Cancellation.Cancel(); $script:generation = $null }
    if ($script:client) {
        if (!$script:remote) {
            try {
                $deadline = New-Object Threading.CancellationTokenSource 1000
                $task = [TechnicalKnowledgeBase.DesktopBridge]::Send($script:client, 'POST', 'shutdown', $null, $deadline.Token)
                $null = $task.Wait(1100)
                $deadline.Dispose()
            } catch { Write-Verbose $_ }
        }
        $script:client.Dispose()
        $script:client = $null
    }
    if ($script:backend) {
        try { if (!$script:backend.WaitForExit(1500)) { $script:backend.Kill() } } catch { Write-Verbose $_ }
        $script:backend.Dispose()
        $script:backend = $null
    }
    if ($script:startup) { Remove-Item -LiteralPath $script:startup.File -Force -ErrorAction SilentlyContinue }
    $script:startup = $null
    $script:importJob = $null
}

function Start-Backend {
    Stop-Backend
    Status (L starting)
    if ($settings.server) {
        $uri = $null
        if (![Uri]::TryCreate($settings.server, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -ne 'https' -or !$script:lanToken) {
            Status (L unencrypted); return
        }
        $script:remote = $true
        $script:client = [TechnicalKnowledgeBase.DesktopBridge]::Client($settings.server, $script:lanToken)
        Check-Health
        Refresh-Collections
        return
    }
    $script:remote = $false
    if (!$script:basePath) {
        $script:basePath = Join-Path $appHome 'Demo'
        if (!(Test-Path -LiteralPath $script:basePath)) {
            $seed = Join-Path $AppRoot 'demo'
            if (Test-Path -LiteralPath $seed) {
                $staging = Join-Path $appHome ('Demo-' + [Guid]::NewGuid().ToString('N'))
                Copy-Item -LiteralPath $seed -Destination $staging -Recurse
                try { [IO.Directory]::Move($staging, $script:basePath) } catch [IO.IOException] {
                    if (!(Test-Path -LiteralPath $script:basePath)) { throw }
                }
            }
        }
    }
    $script:basePath = [IO.Path]::GetFullPath($script:basePath)
    $pathToken = [Guid]::NewGuid().ToString('N')
    $ready = Join-Path $appHome "ready-$pathToken.txt"
    $log = Join-Path $appHome 'backend.log'
    if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -gt 8MB) {
        Move-Item -LiteralPath $log -Destination (Join-Path $appHome 'backend.previous.log') -Force
    }
    $exe = Join-Path $AppRoot 'backend\TechnicalKnowledgeBase.Server.exe'
    if (!(Test-Path -LiteralPath $exe)) { throw "Backend executable missing at $exe" }
    $token = Token
    $configuration = @('--root',$script:basePath,'--app-root',$AppRoot,'--ready',$ready,'--parent',[string]$PID,
        '--threads',[string]$settings.threads,'--port',[string]$settings.port,'--background-indexing',[string]$settings.background,
        '--embedding-model',[string]$settings.encoder)
    if ($settings.modelPath) { $configuration += @('--models',[string]$settings.modelPath) }
    $script:backend = [TechnicalKnowledgeBase.DesktopBridge]::Start($exe, $configuration, $token, $log)
    $script:startup = [pscustomobject]@{ File=$ready; Token=$token; Due=[datetime]::UtcNow.AddSeconds(25); Log=$log }
}

function Display-Results($response) {
    $script:currentResponse = $response
    $controls.Results.Items.Clear()
    $controls.AnswerHeading.Text = L $response.answer.kind
    $controls.AnswerText.Text = $response.answer.text
    $controls.Warning.Text = $response.warning
    $controls.ResultCount.Text = if (!$response.sources.Count) { L noResults } else { '{0} · {1}' -f $response.sources.Count, $response.effectiveMode }
    foreach ($source in $response.sources) {
        $hit = $source.hit
        $loc = if ($hit.cell) { $hit.cell } elseif ($hit.page) { 'p. ' + $(if($hit.printedPage){$hit.printedPage}else{$hit.page}) } else { $hit.section }
        $controls.Results.Items.Add([pscustomobject]@{
            Heading="[$($source.citation)]  $($hit.title)"
            Meta= (@($hit.language.ToUpperInvariant(),$hit.revision,$loc,$hit.equipment,$hit.collection) | Where-Object { $_ }) -join ' · '
            Excerpt=($hit.excerpt -replace '</?mark>', '' -replace '\[\[|\]\]|⟦|⟧', '')
            Hit=$hit; Citation=$source.citation
        }) | Out-Null
    }
    $controls.Details.SelectedItem = $controls.AnswerTab
    $scores = @($response.sources | ForEach-Object { '[{0}] {1:G7}  {2}' -f $_.citation, $_.hit.score, $_.hit.anchorId })
    $controls.Raw.Text = (($response.timing | ConvertTo-Json) + [Environment]::NewLine + ($scores -join [Environment]::NewLine))
    if ($script:smokeStarted -and $SmokeResult -and $controls.Query.Text -eq $SmokeQuery) {
        $observation = @{query=$controls.Query.Text; answer=$controls.AnswerText.Text; sources=$response.sources;
            visibleWindow=$window.IsVisible; hits=$controls.Results.Items.Count;
            requestedMode=$response.requestedMode; effectiveMode=$response.effectiveMode}
        [IO.File]::WriteAllText([IO.Path]::GetFullPath($SmokeResult),($observation | ConvertTo-Json -Depth 10),[Text.Encoding]::UTF8)
    }
}

function Start-Search {
    if (!$script:client -or [string]::IsNullOrWhiteSpace($controls.Query.Text)) { return }
    if ($script:active) { $script:active.Cancel() }
    if ($script:generation) { $script:generation.Cancellation.Cancel(); $script:generation = $null }
    $request = @{ query=$controls.Query.Text.Trim(); mode=(Combo-Value $controls.Retrieval); answer=(Combo-Value $controls.AnswerMode)
        language=$script:uiLanguage; collection=(Combo-Value $controls.Collection); equipment=$controls.Equipment.Text.Trim()
        documentType=(Combo-Value $controls.DocumentType); sourceLanguage=(Combo-Value $controls.SourceLanguage)
        since=$controls.Since.Text.Trim(); until=$controls.Until.Text.Trim(); revision=$controls.Revision.Text.Trim()
        includeSuperseded=($controls.Archived.IsChecked -eq $true); generator=$settings.generator }
    foreach ($key in @($request.Keys)) { if ($request[$key] -is [string] -and !$request[$key]) { $request.Remove($key) } }
    $script:active = New-Object Threading.CancellationTokenSource
    $controls.Cancel.IsEnabled = $true
    $controls.Progress.Visibility = 'Visible'
    $controls.Progress.IsIndeterminate = $true
    Status (L searching)
    Api POST 'search' $request {
        param($response,$state,$error)
        if ($script:active -ne $state.Cancellation) { return }
        $script:active.Dispose()
        $script:active = $null
        if ($error) { Show-Error $error; End-Progress; return }
        Display-Results $response
        if ($state.Request.answer -eq 'generate') { Start-Generation $state.Request }
        else { Status (L ready); End-Progress }
    } ([pscustomobject]@{Request=$request; Cancellation=$script:active}) $script:active
}

function Start-Generation($request) {
    $lines = New-Object 'System.Collections.Concurrent.ConcurrentQueue[string]'
    $stop = New-Object Threading.CancellationTokenSource
    $stop.CancelAfter(130000)
    $task = [TechnicalKnowledgeBase.DesktopBridge]::Stream($script:client, 'generate', ($request | ConvertTo-Json -Compress), $lines, $stop.Token)
    $script:generation = [pscustomobject]@{ Task=$task; Lines=$lines; Cancellation=$stop; Final=$false }
    $controls.AnswerHeading.Text = L generating
}

function End-Progress {
    if (!$script:active -and !$script:generation -and !$script:importJob) {
        $controls.Cancel.IsEnabled = $false
        $controls.Progress.Visibility = 'Collapsed'
    }
}

function Start-Import([string[]] $paths, [bool] $folders) {
    if ($script:remote) { Status (L localOnly); return }
    if (!$paths.Count) { return }
    $options = @{}
    if ($controls.Equipment.Text.Trim()) { $options.equipment = $controls.Equipment.Text.Trim() }
    if ($controls.Revision.Text.Trim()) { $options.revision = $controls.Revision.Text.Trim() }
    if (Combo-Value $controls.Collection) { $options.collection = Combo-Value $controls.Collection }
    if (Combo-Value $controls.SourceLanguage) { $options.language = Combo-Value $controls.SourceLanguage }
    Api POST 'import' @{paths=$paths;approvedFolders=$folders;options=$options} {
        param($result,$unused,$error)
        if ($error) { Show-Error $error; return }
        $script:importJob = $result.id
        $controls.Cancel.IsEnabled = $true
        $controls.Progress.Visibility = 'Visible'
        $controls.Progress.IsIndeterminate = $true
        Status (L pending)
    }
}

function Poll-Import {
    if (!$script:importJob -or $script:importPolling) { return }
    $script:importPolling = $true
    Api GET "jobs/$script:importJob" $null {
        param($progress,$unused,$error)
        $script:importPolling = $false
        if ($error) { Show-Error $error; $script:importJob = $null; End-Progress; return }
        $controls.Progress.IsIndeterminate = ($progress.total -eq 0)
        $controls.Progress.Maximum = [Math]::Max(1, $progress.total)
        $controls.Progress.Value = $progress.completed
        Status ("{0} · {1}/{2} · {3}" -f (L pending),$progress.completed,$progress.total,$progress.status)
        if ($progress.status -in @('completed','failed','cancelled')) {
            $script:importJob = $null
            $controls.Raw.Text = $progress | ConvertTo-Json -Depth 8
            $failed = @($progress.files | Where-Object { $_.status -notin @('indexed','unchanged','imported','metadata-updated') }).Count
            Status ("{0} · {1}/{2} · {3} {4}" -f (L pending),$progress.completed,$progress.total,$progress.status,$(if ($failed) {"($failed)" }))
            End-Progress
            Refresh-Collections
            if ($script:smokeStarted -and $SmokeResult -and $progress.status -eq 'completed') {
                $controls.Query.Text = $SmokeQuery
                foreach ($item in $controls.AnswerMode.Items) {
                    if ($item.Tag -eq 'extractive') { $controls.AnswerMode.SelectedItem = $item }
                }
                Start-Search
            }
        }
    }
}

function Display-Evidence {
    $item = $controls.Results.SelectedItem
    if (!$item) { return }
    $controls.Original.IsEnabled = $false
    $controls.Preview.IsEnabled = $false
    $controls.PageImage.Source = $null
    $controls.EvidenceMeta.Text = $item.Meta
    $controls.EvidenceText.Inlines.Clear()
    foreach ($part in [regex]::Split($item.Hit.excerpt, '(?i)(?:<mark>|\[\[|⟦)(.*?)(?:</mark>|\]\]|⟧)')) {
        $run = New-Object Windows.Documents.Run $part
        if ($controls.EvidenceText.Inlines.Count % 2 -eq 1) { $run.Background = [Windows.Media.Brushes]::LemonChiffon; $run.FontWeight = 'SemiBold' }
        $null = $controls.EvidenceText.Inlines.Add($run)
    }
    $controls.Details.SelectedItem = $controls.EvidenceTab
    $script:source = $null
    Api GET ('source/' + $item.Hit.anchorId) $null {
        param($result,$id,$error)
        if ($error -or !$controls.Results.SelectedItem -or $controls.Results.SelectedItem.Hit.anchorId -ne $id) { return }
        $script:source = $result
        $controls.Original.IsEnabled = ($result.documentType -ne 'note')
        $extension = [IO.Path]::GetExtension([string]$result.filename)
        $controls.Preview.IsEnabled = $extension -in @('.pdf','.png','.jpg','.jpeg','.tif','.tiff','.bmp')
        $controls.EvidenceMeta.Text += [Environment]::NewLine + $result.filename + ' · SHA-256 ' + $result.hash
        if ($result.figureJson) { $controls.EvidenceMeta.Text += [Environment]::NewLine + (L chartLimitation) }
    } $item.Hit.anchorId
}

function Show-Preview {
    if (!$script:source) { return }
    Api GET ("source/$($script:source.anchorId)/preview") $null {
        param($bytes,$id,$error)
        if (!$script:source -or $script:source.anchorId -ne $id) { return }
        if ($error) { Status (L pdfUnavailable); return }
        $stream = New-Object IO.MemoryStream (,$bytes)
        try {
            $image = New-Object Windows.Media.Imaging.BitmapImage
            $image.BeginInit()
            $image.CacheOption = 'OnLoad'
            $image.StreamSource = $stream
            $image.EndInit()
            $controls.PageImage.Source = $image
        } finally { $stream.Dispose() }
    } $script:source.anchorId -Bytes
}

function Open-Original {
    if (!$script:source) { return }
    $sourceRecord = $script:source
    if ($sourceRecord.path -and (Test-Path -LiteralPath $sourceRecord.path)) {
        if ([IO.Path]::GetExtension($sourceRecord.path) -in @('.html','.htm')) {
            Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\notepad.exe') -ArgumentList ('"' + $sourceRecord.path + '"')
        } else {
            Start-Process -FilePath $sourceRecord.path
        }
    } elseif ($script:remote) {
        $save = New-Object Microsoft.Win32.SaveFileDialog
        $save.FileName = [IO.Path]::GetFileName($sourceRecord.filename)
        if ($save.ShowDialog($window)) {
            Api GET ("source/$($sourceRecord.anchorId)/file") $null {
                param($bytes,$target,$error)
                if ($error) { Show-Error $error; return }
                [IO.File]::WriteAllBytes($target,$bytes)
                Status $target
            } $save.FileName -Bytes
        }
    } else { Status (L pdfUnavailable) }
}

function Dialog([string] $title, [int] $width = 560, [int] $height = 580) {
    $dialog = New-Object Windows.Window
    $dialog.Title = $title.Replace('_','')
    $dialog.Width = $width
    $dialog.Height = $height
    $dialog.MinHeight = 250
    $dialog.MinWidth = 440
    $dialog.Owner = $window
    $dialog.WindowStartupLocation = 'CenterOwner'
    $dialog.FontFamily = New-Object Windows.Media.FontFamily 'Segoe UI'
    $dialog.FontSize = 13
    $dialog.Background = [Windows.Media.Brushes]::White
    $panel = New-Object Windows.Controls.StackPanel
    $panel.Margin = '16'
    $scroll = New-Object Windows.Controls.ScrollViewer
    $scroll.VerticalScrollBarVisibility = 'Auto'
    $scroll.Content = $panel
    $dialog.Content = $scroll
    return @{ Window=$dialog; Panel=$panel }
}

function Field($panel, [string] $label, [string] $text, [int] $height = 30, [switch] $Password) {
    $caption = New-Object Windows.Controls.TextBlock
    $caption.Text = $label
    $caption.Margin = '0,6,0,3'
    $null = $panel.Children.Add($caption)
    if ($Password) {
        $field = New-Object Windows.Controls.PasswordBox
        $field.Password = $text
    } else {
        $field = New-Object Windows.Controls.TextBox
        $field.Text = $text
        if ($height -gt 33) { $field.AcceptsReturn = $true; $field.TextWrapping = 'Wrap'; $field.VerticalScrollBarVisibility = 'Auto' }
    }
    $field.Height = $height
    $field.Padding = '6,3'
    [Windows.Automation.AutomationProperties]::SetName($field, $label)
    $null = $panel.Children.Add($field)
    return $field
}

function Buttons($panel) {
    $row = New-Object Windows.Controls.WrapPanel
    $row.Margin = '0,7,0,7'
    $null = $panel.Children.Add($row)
    return $row
}

function Dialog-Button($panel, [string] $label, $data, [scriptblock] $click) {
    $button = New-Object Windows.Controls.Button
    $button.Content = $label
    $button.Padding = '9,5'
    $button.Margin = '0,0,5,5'
    $button.Tag = $data
    $button.Add_Click($click)
    $null = $panel.Children.Add($button)
    return $button
}

function Choose-Folder([string] $description) {
    $chooser = New-Object Windows.Forms.FolderBrowserDialog
    try {
        $chooser.Description = $description
        if ($chooser.ShowDialog() -eq [Windows.Forms.DialogResult]::OK) { return $chooser.SelectedPath }
    } finally { $chooser.Dispose() }
}

function Show-Import {
    if ($script:remote) { Status (L localOnly); return }
    $dialog = Dialog (L import) 550 360
    $dialog.Paths = Field $dialog.Panel (L importPaths) '' 82
    $null = Dialog-Button (Buttons $dialog.Panel) (L importEntered) $dialog {
        param($sender,$eventArg)
        $files = @($sender.Tag.Paths.Text -split '\r?\n' | ForEach-Object { $_.Trim().Trim('"') } | Where-Object { $_ })
        if (!$files.Count) { return }
        try {
            $files = @($files | ForEach-Object { [IO.Path]::GetFullPath($_) })
            $sender.Tag.Window.Close()
            Start-Import $files $false
        } catch { Show-Error $_.Exception }
    }
    $null = Dialog-Button (Buttons $dialog.Panel) (L files) $dialog {
        param($sender,$eventArg)
        $open = New-Object Microsoft.Win32.OpenFileDialog
        $open.Multiselect = $true
        $open.Filter = 'Documents|*.txt;*.md;*.pdf;*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.docx;*.xlsx;*.csv;*.html;*.htm|All files|*.*'
        if ($open.ShowDialog($sender.Tag.Window)) { $sender.Tag.Window.Close(); Start-Import $open.FileNames $false }
    }
    $null = Dialog-Button (Buttons $dialog.Panel) (L folder) $dialog {
        param($sender,$eventArg)
        $folder = Choose-Folder (L folder)
        if ($folder) { $sender.Tag.Window.Close(); Start-Import @($folder) $true }
    }
    $null = $dialog.Window.ShowDialog()
}

function Show-Library {
    $dialog = Dialog (L library) 640 390
    $dialog.Path = Field $dialog.Panel (L library).Replace('_','') $script:basePath
    $null = Dialog-Button (Buttons $dialog.Panel) (L open) $dialog {
        param($sender,$eventArg)
        $path = $sender.Tag.Path.Text.Trim()
        if (!$path) { return }
        try {
            $script:basePath = [IO.Path]::GetFullPath($path)
            $settings.server = ''
            $sender.Tag.Window.Close()
            Start-Backend
        } catch { Show-Error $_.Exception }
    }
    $null = Dialog-Button (Buttons $dialog.Panel) (L folder) $dialog {
        param($sender,$eventArg)
        $path = Choose-Folder (L open)
        if ($path) { $sender.Tag.Path.Text = $path }
    }
    $dialog.Snapshot = Field $dialog.Panel 'Snapshot / Instantané' ''
    $row = Buttons $dialog.Panel
    foreach ($action in @(@('Publish / Publier','snapshot/create'),@('Activate / Activer','snapshot/activate'),@('Backup / Sauvegarder','backup'),@('Restore / Restaurer','restore'),@('Rollback / Revenir','snapshot/rollback'))) {
        $null = Dialog-Button $row $action[0] @{ Dialog=$dialog; Endpoint=$action[1] } {
            param($sender,$eventArg)
            if ($script:remote) { Status (L localOnly); return }
            $path = $sender.Tag.Dialog.Snapshot.Text.Trim()
            if (!$path -and $sender.Tag.Endpoint -ne 'snapshot/rollback') { return }
            $sender.Tag.Dialog.Window.Close()
            Api POST $sender.Tag.Endpoint @{ path=$path } {
                param($result,$unused,$error)
                if ($error) { Show-Error $error; return }
                $controls.Raw.Text = $result | ConvertTo-Json -Depth 7
                Refresh-Collections
                Status (L ready)
            } -Seconds 300
        }
    }
    $null = $dialog.Window.ShowDialog()
}

function Notes-Refresh($dialog) {
    Api GET 'notes' $null {
        param($notes,$view,$error)
        if ($error) { Show-Error $error; return }
        $view.List.Items.Clear()
        foreach ($note in @($notes)) {
            if (!$note) { continue }
            $item = New-Object Windows.Controls.ListBoxItem
            $item.Content = "$($note.title) · $($note.equipment) · v$($note.version)"
            $item.Tag = $note
            $null = $view.List.Items.Add($item)
        }
    } $dialog
}

function Notes-Fill($view,$note) {
    $view.Current = $note
    $view.Title.Text = [string]$note.title
    $view.Body.Text = [string]$note.body
    $view.Author.Text = if ($note) { $note.author } else { $env:USERNAME }
    $view.Language.Text = if ($note) { $note.language } else { $script:uiLanguage }
    $view.Equipment.Text = [string]$note.equipment
    $view.Collection.Text = if ($note) { $note.collection } else { 'Notes' }
    $view.Tags.Text = @($note.tags) -join ', '
}

function Show-Notes {
    if ($script:remote) { Status (L localOnly); return }
    $view = Dialog (L notes) 650 700
    $view.List = New-Object Windows.Controls.ListBox
    $view.List.Height = 88
    $view.List.Tag = $view
    $view.List.Add_SelectionChanged({
        param($sender,$eventArg)
        if ($sender.SelectedItem) { Notes-Fill $sender.Tag $sender.SelectedItem.Tag }
    })
    $null = $view.Panel.Children.Add($view.List)
    $view.Title = Field $view.Panel (L title) ''
    $view.Body = Field $view.Panel (L body) '' 105
    $view.Author = Field $view.Panel (L author) ''
    $view.Language = Field $view.Panel (L language) ''
    $view.Equipment = Field $view.Panel (L equipment) ''
    $view.Collection = Field $view.Panel (L collection) ''
    $view.Tags = Field $view.Panel (L tags) ''
    Notes-Fill $view $null
    $row = Buttons $view.Panel
    $null = Dialog-Button $row (L newNote) $view {
        param($sender,$eventArg)
        $sender.Tag.List.SelectedIndex = -1
        Notes-Fill $sender.Tag $null
    }
    $null = Dialog-Button $row (L save) $view {
        param($sender,$eventArg)
        $view = $sender.Tag
        $note = @{title=$view.Title.Text; body=$view.Body.Text; author=$view.Author.Text; language=$view.Language.Text;
            equipment=$view.Equipment.Text; collection=$view.Collection.Text; tags=@($view.Tags.Text.Split(',') | ForEach-Object {$_.Trim()} | Where-Object { $_ })}
        if ($view.Current) { $note.id = $view.Current.id; $note.expectedVersion = $view.Current.version }
        Api POST 'notes' $note {
            param($saved,$dialog,$error)
            if ($error) { Show-Error $error; return }
            Notes-Fill $dialog $saved
            Notes-Refresh $dialog
            Refresh-Collections
        } $view
    }
    $null = Dialog-Button $row (L remove) $view {
        param($sender,$eventArg)
        $view = $sender.Tag
        if (!$view.Current) { return }
        $choice = [Windows.MessageBox]::Show($view.Window, $view.Current.title, (L remove), 'YesNo', 'Question')
        if ($choice -ne 'Yes') { return }
        Api DELETE ("notes/$($view.Current.id)") $null {
            param($result,$dialog,$error)
            if ($error) { Show-Error $error; return }
            Notes-Fill $dialog $null
            Notes-Refresh $dialog
        } $view
    }
    $null = Dialog-Button $row (L history) $view {
        param($sender,$eventArg)
        if (!$sender.Tag.Current) { return }
        Api GET ("notes/$($sender.Tag.Current.id)/history") $null {
            param($history,$dialog,$error)
            if ($error) { Show-Error $error; return }
            $text = @($history | ForEach-Object { "v$($_.version)  $($_.updatedAt)  $($_.author)" }) -join [Environment]::NewLine
            $null = [Windows.MessageBox]::Show($dialog.Window, $text, (L history))
        } $sender.Tag
    }
    Notes-Refresh $view
    $null = $view.Window.ShowDialog()
}

function Models-Refresh($dialog) {
    Api GET 'models' $null {
        param($models,$view,$error)
        if ($error) { $view.ModelMessage.Text = $error.GetBaseException().Message; return }
        $selected = if ($view.List.SelectedItem) { $view.List.SelectedItem.Tag.definition.id } else { $settings.generator }
        $view.List.Items.Clear()
        foreach ($model in @($models)) {
            if (!$model) { continue }
            $item = New-Object Windows.Controls.ListBoxItem
            $megabytes = [math]::Round((($model.definition.files | Measure-Object -Property bytes -Sum).Sum / 1MB), 1)
            $partial = if ($model.downloadedBytes) { ' · {0:N1} MiB' -f ($model.downloadedBytes / 1MB) } else { '' }
            $item.Content = "$($model.definition.name) · $($model.definition.role) · $($model.definition.languages) · $megabytes MiB · $($model.status)$partial"
            $item.Tag = $model
            $null = $view.List.Items.Add($item)
            if ($model.definition.id -eq $selected) { $view.List.SelectedItem = $item }
        }
    } $dialog
}

function Show-Settings {
    $view = Dialog (L settings) 670 740
    $view.Threads = Field $view.Panel (L threads) ([string]$settings.threads)
    $view.Port = Field $view.Panel (L port) ([string]$settings.port)
    $view.Background = New-Object Windows.Controls.CheckBox
    $view.Background.Content = L background
    $view.Background.IsChecked = [bool]$settings.background
    $view.Background.Margin = '0,8,0,3'
    $null = $view.Panel.Children.Add($view.Background)
    $view.Server = Field $view.Panel (L lanClient) $settings.server
    $view.Token = Field $view.Panel (L lanToken) $script:lanToken -Password
    $view.ModelRoot = Field $view.Panel 'Model folder / Dossier des modèles' $settings.modelPath
    $view.List = New-Object Windows.Controls.ListBox
    $view.List.Height = 180
    $view.List.Margin = '0,7,0,0'
    [Windows.Automation.AutomationProperties]::SetName($view.List,(L models))
    $null = $view.Panel.Children.Add($view.List)
    $view.ModelMessage = New-Object Windows.Controls.TextBlock
    $view.ModelMessage.TextWrapping = 'Wrap'
    $null = $view.Panel.Children.Add($view.ModelMessage)
    $row = Buttons $view.Panel
    $null = Dialog-Button $row (L download) $view {
        param($sender,$eventArg)
        $view = $sender.Tag
        if (!$view.List.SelectedItem -or $view.Download) { return }
        $id = $view.List.SelectedItem.Tag.definition.id
        $view.Download = New-Object Threading.CancellationTokenSource
        $view.ModelMessage.Text = L download
        Api POST ("models/$id/download") $null {
            param($result,$dialog,$error)
            $dialog.Download.Dispose()
            $dialog.Download = $null
            $dialog.ModelMessage.Text = if ($error) { $error.GetBaseException().Message } else { L ready }
            Models-Refresh $dialog
        } $view $view.Download -Seconds 1800
    }
    $null = Dialog-Button $row (L cancel) $view {
        param($sender,$eventArg)
        if ($sender.Tag.Download) { $sender.Tag.Download.Cancel() }
    }
    $null = Dialog-Button $row (L remove) $view {
        param($sender,$eventArg)
        $view = $sender.Tag
        if (!$view.List.SelectedItem -or $view.Download) { return }
        if ([Windows.MessageBox]::Show($view.Window,(L modelDelete),(L models),'YesNo','Question') -ne 'Yes') { return }
        $id = $view.List.SelectedItem.Tag.definition.id
        Api DELETE "models/$id" $null {
            param($result,$dialog,$error)
            if ($error) { $dialog.ModelMessage.Text = $error.GetBaseException().Message }
            Models-Refresh $dialog
        } $view
    }
    $null = Dialog-Button (Buttons $view.Panel) (L restart) $view {
        param($sender,$eventArg)
        $view = $sender.Tag
        $threads = 0; $port = 0
        if (![int]::TryParse($view.Threads.Text,[ref]$threads) -or $threads -lt 1 -or
            ![int]::TryParse($view.Port.Text,[ref]$port) -or $port -lt 0 -or $port -gt 65535) { return }
        $settings.threads = $threads
        $settings.port = $port
        $settings.background = ($view.Background.IsChecked -eq $true)
        $settings.modelPath = $view.ModelRoot.Text.Trim()
        if ($view.List.SelectedItem -and $view.List.SelectedItem.Tag.definition.role -eq 'generation') {
            $settings.generator = $view.List.SelectedItem.Tag.definition.id
        }
        if ($view.List.SelectedItem -and $view.List.SelectedItem.Tag.definition.role -eq 'embedding') {
            $settings.encoder = $view.List.SelectedItem.Tag.definition.id
        }
        $script:lanToken = $view.Token.Password
        $settings.server = ''
        Save-Settings
        $settings.server = $view.Server.Text.Trim()
        $view.Window.Close()
        try { Start-Backend } catch { Show-Error $_.Exception }
    }
    if (!$script:remote) { Models-Refresh $view }
    $null = $view.Window.ShowDialog()
}

$controls.Library.Add_Click({ Show-Library })
$controls.Import.Add_Click({ Show-Import })
$controls.Notes.Add_Click({ Show-Notes })
$controls.Settings.Add_Click({ Show-Settings })
$controls.Search.Add_Click({ Start-Search })
$controls.Results.Add_SelectionChanged({ Display-Evidence })
$controls.Retrieval.Add_PreviewKeyDown({ $script:retrievalTouched = $true })
$controls.Retrieval.Add_PreviewMouseDown({ $script:retrievalTouched = $true })
$controls.Original.Add_Click({ Open-Original })
$controls.Preview.Add_Click({ Show-Preview })
$controls.Example.Add_Click({
    $controls.Query.Text = L exampleQuery
    foreach ($item in $controls.AnswerMode.Items) { if ($item.Tag -eq 'facts') { $controls.AnswerMode.SelectedItem = $item } }
    Start-Search
})
$controls.Language.Add_Click({
    $script:uiLanguage = if ($script:uiLanguage -eq 'en') { 'fr' } else { 'en' }
    $settings.language = $script:uiLanguage
    $remoteAddress = $settings.server
    $settings.server = ''
    Save-Settings
    $settings.server = $remoteAddress
    Translate
    if ($script:client) { Refresh-Collections; Status (L ready) }
})
$controls.Report.Add_Click({
    $report = Join-Path $AppRoot 'report.html'
    if (Test-Path -LiteralPath $report) { Start-Process -FilePath $report }
    else { Status (L pdfUnavailable) }
})
$controls.Cancel.Add_Click({
    if ($script:active) { $script:active.Cancel(); $script:active = $null }
    if ($script:generation) {
        $script:generation.Cancellation.Cancel()
        $controls.AnswerText.Text = ''
        $script:generation = $null
    }
    if ($script:importJob) { Api DELETE "jobs/$script:importJob" $null { param($r,$d,$e) if($e){ Show-Error $e } } }
    End-Progress
    Status (L cancelled)
})
$controls.Query.Add_KeyDown({ param($sender,$keyEvent) if ($keyEvent.Key -eq 'Enter') { $keyEvent.Handled = $true; Start-Search } })
$window.Add_PreviewKeyDown({
    param($sender,$keyEvent)
    if ($keyEvent.Key -eq 'F' -and [Windows.Input.Keyboard]::Modifiers -eq 'Control') { $null = $controls.Query.Focus(); $keyEvent.Handled = $true }
})
$window.Add_Drop({
    param($sender,$dropEvent)
    if ($dropEvent.Data.GetDataPresent([Windows.DataFormats]::FileDrop)) {
        $files = @($dropEvent.Data.GetData([Windows.DataFormats]::FileDrop) | Where-Object { [IO.File]::Exists($_) })
        if ($files.Count) { Start-Import $files $false }
    }
})

$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(80)
$timer.Add_Tick({
    if ($script:closed) { return }
    if ($script:startup) {
        if (Test-Path -LiteralPath $script:startup.File) {
            try {
                $endpoint = (Get-Content -LiteralPath $script:startup.File -Raw -Encoding UTF8).Trim()
                $script:client = [TechnicalKnowledgeBase.DesktopBridge]::Client($endpoint, $script:startup.Token)
                Remove-Item -LiteralPath $script:startup.File -Force
                $script:startup = $null
                Check-Health
                Refresh-Collections
            } catch { Show-Error $_.Exception; $script:startup = $null }
        } elseif ($script:backend.HasExited -or [datetime]::UtcNow -gt $script:startup.Due) {
            Status ("Backend: " + $script:startup.Log)
            $script:startup = $null
        }
    }
    foreach ($job in @($script:work.ToArray())) {
        if (!$job.Task.IsCompleted) { continue }
        $null = $script:work.Remove($job)
        $result = $null; $errorResult = $null
        try {
            $bytes = $job.Task.GetAwaiter().GetResult()
            if ($job.Bytes) { $result = $bytes }
            elseif ($bytes.Length) { $result = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json }
        } catch { $errorResult = $_.Exception }
        try { if ($job.Callback) { & $job.Callback $result $job.Data $errorResult } }
        catch { Show-Error $_.Exception }
        finally { if ($job.Owns) { $job.Cancellation.Dispose() } }
    }
    if ($script:generation) {
        $line = ''
        while ($script:generation.Lines.TryDequeue([ref]$line)) {
            try {
                $eventData = $line | ConvertFrom-Json
                if ($eventData.type -eq 'sources' -and $script:currentResponse) {
                    $script:currentResponse.sources = $eventData.sources
                    Display-Results $script:currentResponse
                    $controls.AnswerHeading.Text = L generating
                }
                if ($eventData.type -eq 'delta') { $controls.AnswerText.Text += $eventData.text }
                if ($eventData.type -in @('error','complete')) {
                    $script:generation.Final = $true
                    $controls.AnswerText.Text = $eventData.text
                    $controls.AnswerHeading.Text = if ($eventData.valid) { L generated } else { L generatedInvalid }
                    $controls.Raw.Text += [Environment]::NewLine + ($eventData | ConvertTo-Json -Depth 8)
                }
            } catch { Show-Error $_.Exception }
        }
        if ($script:generation.Task.IsCompleted) {
            if (!$script:generation.Final) {
                $controls.AnswerText.Text = ''
                $controls.AnswerHeading.Text = L generatedInvalid
                if ($script:generation.Task.IsFaulted) { Show-Error $script:generation.Task.Exception }
            } else { Status (L ready) }
            $script:generation.Cancellation.Dispose()
            $script:generation = $null
            End-Progress
        }
    }
    if ($script:client -and [datetime]::UtcNow -gt $script:lastPoll.AddMilliseconds(950)) {
        $script:lastPoll = [datetime]::UtcNow
        Poll-Import
    }
})
$window.Add_Closed({ $script:closed = $true; $timer.Stop(); Stop-Backend })
$window.Add_ContentRendered({
    $null = $controls.Query.Focus()
    if (!$script:backend -and !$script:client -and !$script:startup) {
        try { Start-Backend } catch { Show-Error $_.Exception }
    }
})
Translate
$timer.Start()
$null = $window.ShowDialog()
