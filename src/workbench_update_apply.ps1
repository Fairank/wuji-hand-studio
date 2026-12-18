param([Parameter(Mandatory=$true)][string]$PlanFile,[switch]$ValidateOnly)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$plan=$null
$resultValidated=$false
$versionVerified=$false
$launchStarted=$false
$readyVerified=$false
$applicationExited=$false
$installerExitCode=$null
$setupLog=$null
function PlainPath([string]$path) {
    $item=Get-Item -LiteralPath $path -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Update paths must not be redirects' }
    return $item
}
function InstallerPath {
    [void](PlainPath $root);[void](PlainPath $updates)
    $folder=$updates
    if ($null -ne $plan.versioned -and $plan.versioned -isnot [bool]) { throw 'Invalid update layout' }
    if ($plan.versioned) {
        $versions=Join-Path $updates 'versions'
        [void](PlainPath $versions)
        $folder=Join-Path $versions $plan.version
        [void](PlainPath $folder)
    }
    $file=Join-Path $folder ('HandWorkbench-'+$plan.version+'-windows-x64-setup.exe')
    if ($plan.installer -ne $file) { throw 'Unexpected staged installer path' }
    return $file
}
function AssertSetupLogVacant {
    if (Get-Item -LiteralPath $setupLog -Force -ErrorAction SilentlyContinue) {
        throw 'Installer log path already exists for this attempt'
    }
}
function SetupLogName {
    $entry=Get-Item -LiteralPath $setupLog -Force -ErrorAction SilentlyContinue
    if ($entry -is [IO.FileInfo] -and ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0) {
        return $entry.Name
    }
}
function Result([string]$phase,[string]$errorText='') {
    if ($null -eq $plan -or -not $resultValidated) { return }
    $record=@{token=$plan.token;phase=$phase;version=$plan.version;sha256=$plan.sha256;error=$errorText;version_verified=$versionVerified;launch_started=$launchStarted;at=[DateTime]::UtcNow.ToString('o')}
    $record.ready_verified=$readyVerified
    if ($launchStarted) { $record.launched_pid=$restarted.Id }
    if ($null -ne $installerExitCode) {
        $record.installer_exit_code=$installerExitCode
        $logName=SetupLogName
        if ($logName) { $record.setup_log=$logName }
    }
    [IO.File]::WriteAllText($plan.result_file,($record|ConvertTo-Json -Compress),(New-Object Text.UTF8Encoding($false)))
}
function Wait-WorkbenchReady($process) {
    # A successful process creation can be followed by a startup failure.
    # Read only the listener announced by this exact new desktop process.
    $watch=[Diagnostics.Stopwatch]::StartNew()
    $windowFile=Join-Path $root 'native-window.json'
    while ($watch.Elapsed.TotalSeconds -lt 60) {
        if ($process.HasExited) { throw 'Updated application exited before becoming ready' }
        $windowState=$null
        try {
            $entry=PlainPath $windowFile
            if ($entry.Length -le 65536) {
                $windowState=Get-Content -Raw -Encoding UTF8 -LiteralPath $windowFile | ConvertFrom-Json
            }
        } catch { $windowState=$null }
        if ($windowState.pid -eq $process.Id -and ($windowState.port -is [int] -or $windowState.port -is [long]) -and $windowState.port -ge 1024 -and $windowState.port -le 65535) {
            $probe=$null
            try {
                $probe=Invoke-RestMethod -Uri ('http://127.0.0.1:'+$windowState.port+'/api/desktop') -MaximumRedirection 0 -TimeoutSec 2
            } catch { $probe=$null }
            if ($null -ne $probe) {
                if ($probe.native -ne $true -or $probe.edition -cne 'workbench' -or $probe.version -cne $plan.version -or [int]$probe.pid -ne $process.Id -or [IO.Path]::GetFullPath($probe.data_dir) -ne $root) {
                    throw 'Updated application identity changed during restart'
                }
                if ($probe.ui_failed -eq $true) { throw 'Updated workbench failed its main window controls and styles check' }
                if ($probe.ready -is [bool] -and $probe.ready) {
                    if ($process.HasExited -or $process.Path -ne $exe) { throw 'Updated application process changed' }
                    return
                }
            }
        }
        Start-Sleep -Milliseconds 250
    }
    throw 'Timed out waiting for the updated application window'
}
try {
    $file=PlainPath $PlanFile
    if ($file.Length -gt 65536) { throw 'Update plan exceeds its limit' }
    $plan=Get-Content -LiteralPath $PlanFile -Raw -Encoding UTF8|ConvertFrom-Json
    if ($plan.schema -ne 1 -or $plan.app_id -cne '44DF38B2-39A0-491F-B154-E587231C83CE' -or $plan.repository -cne 'Fairank/wuji-hand-studio' -or $plan.token -cnotmatch '^[a-f0-9]{32}$' -or $plan.sha256 -cnotmatch '^[a-f0-9]{64}$' -or $plan.version -cnotmatch '^\d{1,4}\.\d{1,4}\.\d{1,4}$') { throw 'Invalid application update identity' }
    $root=[IO.Path]::GetFullPath($plan.data_dir)
    $updates=Join-Path $root 'updates'
    $expectedPlan=Join-Path $updates ('apply-'+$plan.token+'.json')
    $expectedResult=Join-Path $updates ('apply-'+$plan.token+'.result.json')
    if ([IO.Path]::GetFullPath($PlanFile) -ne $expectedPlan -or $plan.result_file -ne $expectedResult) { $plan=$null;throw 'Unexpected update plan location' }
    [void](PlainPath $root);[void](PlainPath $updates)
    if (Test-Path -LiteralPath $expectedResult) { [void](PlainPath $expectedResult) }
    $resultValidated=$true
    $setupLog=Join-Path $updates ('apply-'+$plan.token+'.setup.log')
    AssertSetupLogVacant
    $installer=InstallerPath
    $payload=PlainPath $installer
    if ($payload.Length -le 2 -or $payload.Length -gt 1073741824 -or (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant() -cne $plan.sha256) { throw 'Installer hash or size mismatch' }
    $exe=[IO.Path]::GetFullPath($plan.executable)
    if ([IO.Path]::GetFileName($exe) -cne 'HandWorkbench.exe') { throw 'Unexpected application executable' }
    [void](PlainPath $exe)
    $origin=[Uri]$plan.origin
    if ($origin.Scheme -cne 'http' -or $origin.Host -cne '127.0.0.1' -or $origin.Port -lt 1024 -or $origin.Port -gt 65535 -or $origin.AbsolutePath -ne '/' -or $origin.Query -or $origin.Fragment -or $origin.UserInfo) { throw 'Expected the local workbench origin' }
    $base=$origin.GetLeftPart([UriPartial]::Authority)
    $info=Invoke-RestMethod -Uri ($base+'/api/desktop') -TimeoutSec 10
    if (-not $info.native -or $info.edition -cne 'workbench' -or $info.version -cne $plan.old_version -or [int]$info.pid -ne [int]$plan.expected_app_pid -or [IO.Path]::GetFullPath($info.data_dir) -ne $root) { throw 'The running workbench identity changed' }
    $appProcess=Get-Process -Id $info.pid
    if ($appProcess.Path -ne $exe) { throw 'The workbench executable identity changed' }
    $started=$appProcess.StartTime.ToUniversalTime().Ticks
    $state=Invoke-RestMethod -Uri ($base+'/api/state') -TimeoutSec 10
    $headers=@{'X-Console-Token'=$state.csrf;'Origin'=$base}
    # Each server request has one 10 s budget, including discovery yielding,
    # hash/preflight and close cleanup. The client leaves response headroom.
    # A timeout is a failed attempt; never retry close/install automatically.
    $request=@{operation='prepare_update';version=$plan.version;sha256=$plan.sha256;versioned=[bool]$plan.versioned}|ConvertTo-Json -Compress
    $ready=Invoke-RestMethod -Uri ($base+'/api/desktop') -Method Post -Headers $headers -ContentType 'application/json' -Body $request -TimeoutSec 15
    if (-not $ready.ok -or $ready.sha256 -cne $plan.sha256 -or $ready.installer -ne $installer) { throw 'Application update preflight failed' }
    $owner=Get-Process -Id $info.pid -ErrorAction Stop
    if (-not $owner -or $owner.StartTime.ToUniversalTime().Ticks -ne $started -or $owner.Path -ne $exe) {
        throw 'The original workbench was replaced before closing'
    }
    if ($ValidateOnly) { Result 'validated';exit 0 }
    $request=@{operation='close_idle'}|ConvertTo-Json -Compress
    try {
        $closing=Invoke-RestMethod -Uri ($base+'/api/desktop') -Method Post -Headers $headers -ContentType 'application/json' -Body $request -TimeoutSec 15
        if (-not $closing.ok) { throw 'The workbench could not close while idle' }
    } catch {
        if (Get-Process -Id $info.pid -ErrorAction SilentlyContinue) { throw }
    }
    $deadline=[DateTime]::UtcNow.AddSeconds(25)
    while ($true) {
        $live=Get-Process -Id $info.pid -ErrorAction SilentlyContinue
        if (-not $live -or $live.StartTime.ToUniversalTime().Ticks -ne $started) { break }
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Application did not exit; installer was not started' }
        Start-Sleep -Milliseconds 200
    }
    $applicationExited=$true
    $installer=InstallerPath
    [void](PlainPath $installer)
    if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant() -cne $plan.sha256) { throw 'Installer changed after preflight' }
    [void](PlainPath $root);[void](PlainPath $updates)
    AssertSetupLogVacant
    # Inno's existing progress window stays visible after the workbench closes.
    # /SILENT skips setup questions but does not hide installation progress.
    $arguments=@('/SILENT','/SUPPRESSMSGBOXES','/NORESTART','/CURRENTUSER','/NOCLOSEAPPLICATIONS','/NORESTARTAPPLICATIONS',('/DIR="'+[IO.Path]::GetDirectoryName($exe)+'"'),('/LOG="'+$setupLog+'"'))
    Result 'installing'
    $installed=Start-Process -FilePath $installer -ArgumentList $arguments -WindowStyle Normal -PassThru -Wait
    $installerExitCode=$installed.ExitCode
    if ($installerExitCode -ne 0) {
        $reason='Installer exited with code '+$installerExitCode
        if ($installerExitCode -eq 7) { $reason='Installer stopped during preparation (code 7)' }
        if (SetupLogName) { $reason+=[Environment]::NewLine+'Setup log: '+$setupLog }
        throw $reason
    }
    $editionPath=Join-Path ([IO.Path]::GetDirectoryName($exe)) '_internal\edition.json'
    $editionFile=PlainPath $editionPath
    if ($editionFile.Length -ge 65536) { throw 'Installed application identity exceeds its limit' }
    $edition=Get-Content -LiteralPath $editionPath -Raw -Encoding UTF8|ConvertFrom-Json
    if ($edition.name -cne 'workbench' -or $edition.product_id -cne 'hand-workbench' -or $edition.version -cne $plan.version) { throw 'Installed application version does not match the update' }
    [void](PlainPath $exe)
    $versionVerified=$true
    Result 'restarting'
    $restarted=Start-Process -FilePath $exe -WindowStyle Normal -PassThru
    if ($null -eq $restarted -or $restarted.Id -le 0) { throw 'Updated application did not start' }
    $launchStarted=$true
    Wait-WorkbenchReady $restarted
    $readyVerified=$true
    Result 'installed'
    exit 0
} catch {
    $failureText=$_.Exception.Message
    if ($versionVerified -and !$readyVerified) { $failureText='Installation succeeded, but restart was not verified. '+$failureText }
    try { Result 'error' $failureText } catch { }
    if ($applicationExited) {
        # The original window is gone. Use the system dialog so this failure
        # cannot disappear into a hidden helper's result file.
        try {
            $notice=New-Object -ComObject WScript.Shell
            [void]$notice.Popup(('Hand Workbench update did not complete.'+[Environment]::NewLine+[Environment]::NewLine+$failureText+[Environment]::NewLine+[Environment]::NewLine+'Open Hand Workbench and retry the update.'),0,'Hand Workbench',16)
        } catch { }
    }
    exit 1
}
