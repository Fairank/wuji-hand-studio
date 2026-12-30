# Run only for an endpoint observed in the current passive device scan.
# No default gateway, persistent address, DHCP setting or device is modified.
param([Parameter(Mandatory=$true)][string]$ScanMarker,
      [Parameter(Mandatory=$true)][ValidatePattern('\A[0-9a-f]{32}\z')][string]$ScanToken,
      [Parameter(Mandatory=$true)][ValidatePattern('\A[1-9][0-9]{9}\z')][string]$ValidUntil,
      [Parameter(Mandatory=$true)][string]$ResultFile,
      [Parameter(Mandatory=$true)][string]$DeviceAddress,
      [Parameter(Mandatory=$true)][ValidateLength(1,640)][string]$Adapters,
      [string]$PreviousReceiptPath)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'network_auto_address.ps1')

function Read-ObservedJson([string]$Path) {
    $file=Get-Item -LiteralPath $Path
    if($file.PSIsContainer -or $file.Length -gt 16384 -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)){
        throw 'Invalid network evidence'
    }
    [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json
}

function Test-ObservedNumber($Value) {
    # ConvertFrom-Json emits Int32 on Windows PowerShell and Int64 on Core.
    ($Value -is [int] -or $Value -is [long]) -and $Value -gt 0 -and $Value -le [int]::MaxValue
}

function Confirm-ObservedOwner([switch]$Cleanup) {
    $lease=Read-ObservedJson $ScanMarker
    if($lease.kind -isnot [string] -or $lease.kind -cne 'scan' -or
       $lease.token -isnot [string] -or $lease.token -cne $ScanToken -or
       !(Test-ObservedNumber $lease.pid) -or $lease.start -isnot [string] -or
       $lease.start -cnotmatch '\A\d{16,20}\z'){throw 'Discovery ownership changed'}
    $owner=Get-Process -Id ([int]$lease.pid) -ErrorAction Stop
    if($owner.StartTime.ToUniversalTime().ToFileTimeUtc().ToString() -cne $lease.start){throw 'Discovery process changed'}
    $now=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    $age=$now-[double]$lease.created
    if(!$Cleanup -and ([long]$ValidUntil -lt $now -or [long]$ValidUntil -gt ($now+30) -or
       [double]::IsNaN($age) -or $age -gt 110 -or $age -lt -2 -or (Test-Path -LiteralPath $cancelFile))){
        throw 'Discovery cancelled or expired'
    }
}

function Test-PrivateHost([string]$Value) {
    if($Value -cnotmatch '\A192\.168\.[0-9]{1,3}\.[0-9]{1,3}\z'){return $false}
    $ip=[Net.IPAddress]::Parse($Value)
    return ($Value -ceq $ip.ToString() -and $ip.GetAddressBytes()[3] -in 1..254)
}

function Confirm-ObservedReceiptPath([string]$Path) {
    if([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Path)) -ine $directory -or
       [IO.Path]::GetFileName($Path) -cnotmatch '\Aobserved-[0-9a-f]{32}\.json\z'){throw 'Unexpected network receipt path'}
}

function Get-ObservedRoutes([string]$Store) {
    try { Get-NetRoute -PolicyStore $Store -ErrorAction Stop }
    catch { if($_.CategoryInfo.Category -ne 'ObjectNotFound'){throw} }
}

function Get-ObservedBoot {
    # Windows can reuse an interface and route InstanceID after reboot.
    $os=Get-CimInstance -ClassName Win32_OperatingSystem -Property LastBootUpTime -ErrorAction Stop
    $os.LastBootUpTime.ToUniversalTime().ToFileTimeUtc().ToString()
}

# Re-read both stores before a write. A second route, including a persistent
# version of an otherwise matching route, cannot belong to this helper.
function Confirm-ObservedRoutes([array]$Expected) {
    $active=@(Get-ObservedRoutes ActiveStore)
    $saved=@(Get-ObservedRoutes PersistentStore)
    if(@($saved | Where-Object DestinationPrefix -eq $prefix).Count){throw 'A persistent device route exists'}
    $rows=@($active | Where-Object DestinationPrefix -eq $prefix)
    if($rows.Count -ne $Expected.Count){throw 'Unexpected device route'}
    foreach($proof in $Expected){
        $match=@($rows | Where-Object { $_.InterfaceIndex -eq $proof.interface_index -and
            $_.RouteMetric -eq 5 -and $_.NextHop -eq '0.0.0.0' -and [string]$_.Protocol -in 'NetMgmt','3' -and
            [string]$_.Publish -in 'No','0' -and $_.InstanceID -and $_.InstanceID -ceq $proof.route_instance })
        if($match.Count -ne 1){throw 'The device route instance changed'}
    }
    if(($active+$saved) | Where-Object {$_.InterfaceIndex -in $ports.index -and $_.DestinationPrefix -in '0.0.0.0/0','::/0'}){
        throw 'Ethernet gateway present'
    }
    foreach($route in ($active+$saved)){
        if($route.DestinationPrefix -match '^([0-9.]+)/([1-9]|[12][0-9]|3[01])$' -and
           ($route.InterfaceIndex -notin $ports.index -or $route.NextHop -ne '0.0.0.0') -and
           (Test-WujiOnLink $Matches[1] ([int]$Matches[2]) $DeviceAddress)){
            throw 'Another route already covers the device subnet'
        }
    }
    $rows
}

function Confirm-ObservedPort($Port,$Current) {
    if(!$Current){$Current=@(Get-NetAdapter -Physical -ErrorAction Stop)}
    $nic=@($Current | Where-Object ifIndex -eq $Port.index)
    if($nic.Count -ne 1 -or $nic[0].Status -ne 'Up' -or $nic[0].InterfaceType -ne 6 -or
        [Guid]$nic[0].InterfaceGuid -ne $Port.guid){throw 'Ethernet adapter changed'}
}

function Confirm-ObservedNetwork([switch]$Initial,[switch]$Committed) {
    Confirm-ObservedOwner -Cleanup:$Committed
    $active=@(Get-WujiAutomaticAddresses 'IPv4' ActiveStore)
    $saved=@(Get-WujiAutomaticAddresses 'IPv4' PersistentStore)
    $all=$active+$saved
    $physical=@(Get-NetAdapter -Physical -ErrorAction Stop | Where-Object {
        $_.Status -eq 'Up' -and $_.InterfaceType -eq 6
    })
    $links=@($physical | ForEach-Object {"$($_.InterfaceGuid)/$($_.ifIndex)"} | Sort-Object) -join ','
    if($Initial){$original['links']=$links}
    elseif($links -ne $original['links']){throw 'Ethernet links changed'}
    foreach($nic in $physical){
        if($nic.ifIndex -in $ports.index){continue}
        $assigned=@($all | Where-Object {$_.InterfaceIndex -eq $nic.ifIndex -and $_.IPAddress -notlike '169.254.*'})
        if($assigned | Where-Object {$_.PrefixLength -ne 24 -or $_.IPAddress -notlike '192.168.*'}){continue}
        if(!((@(Get-ObservedRoutes ActiveStore)+@(Get-ObservedRoutes PersistentStore)) | Where-Object {
            $_.InterfaceIndex -eq $nic.ifIndex -and $_.DestinationPrefix -in '0.0.0.0/0','::/0'
        })){throw 'A potential Ethernet adapter was not included'}
    }
    if($DeviceAddress -in $all.IPAddress){throw 'The requested device address belongs to this computer'}
    $v6=@(Get-WujiAutomaticAddresses 'IPv6' ActiveStore)+@(Get-WujiAutomaticAddresses 'IPv6' PersistentStore)
    if($v6 | Where-Object {$_.InterfaceIndex -in $ports.index -and $_.IPAddress -notmatch '^fe[89ab][0-9a-f]:'}){
        throw 'The Ethernet adapter already has IPv6 service'
    }
    $dns=@(Get-DnsClientServerAddress -ErrorAction Stop | Where-Object {$_.InterfaceIndex -in $ports.index})
    if($dns | Where-Object {$_.ServerAddresses | Where-Object {$_ -and $_ -notmatch '^fec0:0:0:ffff::[123](%\d+)?$'}}){
        throw 'The Ethernet adapter has DNS servers'
    }
    foreach($row in $active){
        if($row.InterfaceIndex -notin $ports.index -and $row.AddressState -eq 'Preferred' -and
            (Test-WujiOnLink $row.IPAddress $row.PrefixLength $DeviceAddress)){throw 'A different network overlaps the device subnet'}
    }
    foreach($port in $ports){
        Confirm-ObservedPort $port $physical
        $own=@($all | Where-Object {$_.InterfaceIndex -eq $port.index -and $_.IPAddress -notlike '169.254.*'})
        foreach($ip in $own){
            if(!(Test-PrivateHost $ip.IPAddress) -or $ip.PrefixLength -ne 24 -or $ip.PrefixOrigin -ne 'Manual' -or
               ($ip.IPAddress.StartsWith($subnet) -and $ip.IPAddress -ne $port.source)){
                throw 'The adapter is already configured for another network'
            }
        }
        if($all | Where-Object {$_.IPAddress -eq $port.source -and $_.InterfaceIndex -ne $port.index}){
            throw 'Source address is in use on another adapter'
        }
        # Exclude this attempt's temporary source and APIPA. Other static
        # addresses must survive unchanged, including on a dual-subnet NIC.
        $identity=@($own | Where-Object {!$temporary.ContainsKey($port.index) -or $_.IPAddress -ne $port.source} |
            ForEach-Object { $_.IPAddress } | Sort-Object) -join ','
        if($Initial){$original[$port.index]=$identity}
        elseif($identity -ne $original[$port.index]){throw 'Ethernet configuration changed'}
        $local=@($active | Where-Object IPAddress -eq $port.source)
        if($Initial){
            $port.existing=($local.Count -gt 0)
            if(!$port.existing -and ($port.source -in $saved.IPAddress -or $port.source -notmatch '\.[5-9][0-9]\z')){
                throw 'Unsafe source address proposal'
            }
        }
        if($port.existing -or $temporary.ContainsKey($port.index)){
            if($local.Count -ne 1 -or $local[0].AddressState -ne 'Preferred' -or $local[0].SkipAsSource){
                throw 'The source address changed'
            }
        } elseif($local.Count){throw 'An unexpected address appeared'}
    }
    $null=Confirm-ObservedRoutes $expected
    Confirm-ObservedOwner -Cleanup:$Committed
}

function Wait-ObservedAddress($Port) {
    $elapsed=[Diagnostics.Stopwatch]::StartNew()
    do {
        Confirm-ObservedOwner
        $rows=@(Get-WujiAutomaticAddresses 'IPv4' ActiveStore $Port.index | Where-Object IPAddress -eq $Port.source)
        if($rows.Count -eq 1 -and $rows[0].AddressState -eq 'Preferred'){return}
        if($rows.Count -gt 1 -or ($rows.Count -and $rows[0].AddressState -ne 'Tentative')){throw 'Duplicate IPv4 address'}
        Start-Sleep -Milliseconds 150
    } while($elapsed.Elapsed.TotalSeconds -lt 6)
    throw 'Address validation timed out'
}

function Remove-ObservedSource([int]$Index) {
    if($temporary.ContainsKey($Index)){
        # This context belongs only to the exact temporary address we added.
        Remove-WujiTemporaryAddress -Context $temporary[$Index]
        $temporary.Remove($Index)
    }
}

function Invoke-ObservedSetup {
    if(!(Test-PrivateHost $DeviceAddress)){throw 'Invalid device address'}
    $subnet=$DeviceAddress.Substring(0,$DeviceAddress.LastIndexOf('.')+1)
    $prefix=$DeviceAddress+'/32'
    $ports=@()
    foreach($spec in $Adapters.Split(';')){
        $fields=$spec.Split(',')
        if($fields.Count -ne 3 -or $fields[0] -cne ([Guid]$fields[0]).ToString() -or [Guid]$fields[0] -eq [Guid]::Empty -or
           $fields[1] -cnotmatch '\A[1-9][0-9]{0,9}\z' -or !(Test-PrivateHost $fields[2]) -or !$fields[2].StartsWith($subnet) -or
           $fields[2] -eq $DeviceAddress -or $fields[2] -in $ports.source -or [int]$fields[1] -in $ports.index -or
           $fields[0] -in $ports.guid -or $ports.Count -ge 8){throw 'Invalid Ethernet adapter request'}
        $ports+=[pscustomobject]@{guid=$fields[0];index=[int]$fields[1];source=$fields[2];existing=$false}
    }
    $expected=@()
    $original=@{}
    $old=$null
    if($PreviousReceiptPath){
        Confirm-ObservedReceiptPath $PreviousReceiptPath
        $old=Read-ObservedJson $PreviousReceiptPath
        $previous=@($ports | Where-Object {$_.guid -ceq $old.adapter -and $_.index -eq $old.interface_index})
        if($old.kind -isnot [string] -or $old.kind -cne 'observed-device-v1' -or $old.ok -isnot [bool] -or !$old.ok -or
           $old.persistent -isnot [bool] -or $old.persistent -or !(Test-ObservedNumber $old.interface_index) -or
           $old.device -isnot [string] -or $old.route -isnot [string] -or !(Test-ObservedNumber $old.route_metric) -or
           $old.boot -isnot [string] -or $old.boot -cne (Get-ObservedBoot) -or $old.address -isnot [string] -or
           $old.device -cne $DeviceAddress -or $old.route -cne $prefix -or $old.route_metric -ne 5 -or
           $old.route_instance -isnot [string] -or !$old.route_instance -or $previous.Count -ne 1 -or
           $old.address -cne ($previous[0].source+'/24')){throw 'Unverified previous device route'}
        $expected+= $old
    }
    Confirm-ObservedNetwork -Initial
    if($old -and !$previous[0].existing){throw 'Previous device route lost its source'}
    foreach($port in $ports){
        if(!$port.existing){
            Confirm-ObservedNetwork
            Confirm-ObservedPort $port
            Confirm-ObservedOwner
            $temporary[$port.index]=Add-WujiTemporaryAddress -InterfaceIndex $port.index -Address $port.source
            Wait-ObservedAddress $port
        }
    }
    Confirm-ObservedNetwork
    $winner=$null
    foreach($port in $ports){
        Confirm-ObservedOwner
        Confirm-ObservedPort $port
        $answer=Resolve-WujiNeighbor -InterfaceIndex $port.index -Source $port.source -Target $DeviceAddress
        if($answer){
            if($winner){throw 'Multiple Ethernet adapters responded'}
            $winner=$port
            $mac=$answer
        }
    }
    Confirm-ObservedNetwork
    if(!$winner){throw 'No Ethernet adapter responded'}
    if($ports.Count -gt 1){
        foreach($port in $ports){
            Confirm-ObservedOwner
            Confirm-ObservedPort $port
            $answer=Resolve-WujiNeighbor -InterfaceIndex $port.index -Source $port.source -Target $DeviceAddress
            if(($port -eq $winner -and $answer -cne $mac) -or ($port -ne $winner -and $answer)){
                throw 'The responding Ethernet adapter changed'
            }
        }
    }
    foreach($port in $ports){
        if($port -ne $winner){Remove-ObservedSource $port.index}
    }
    Confirm-ObservedNetwork
    $receipt=@{kind='observed-device-v1';ok=$true;device=$DeviceAddress;adapter=$winner.guid;interface_index=$winner.index
        address=($winner.source+'/24');mac=$mac;route=$null;route_metric=5;route_instance=$null
        temporary_address=$null;persistent=$false;gateway_changed=$false;motors_started=$false}
    if(!$winner.existing){$receipt.temporary_address=$receipt.address}
    $matching=@($ports | Where-Object {$_.existing -or $_ -eq $winner})
    if($old -and $old.interface_index -eq $winner.index){
        $receipt.route=$prefix
        $receipt.route_instance=$old.route_instance
        $receipt.boot=$old.boot
    } elseif($matching.Count -gt 1 -or $old){
        $receipt.boot=Get-ObservedBoot
        Confirm-ObservedPort $winner
        Confirm-ObservedOwner
        $created=New-NetRoute -DestinationPrefix $prefix -InterfaceIndex $winner.index -NextHop '0.0.0.0' -RouteMetric 5 -PolicyStore ActiveStore -ErrorAction Stop
        $receipt.route=$prefix
        $receipt.route_instance=[string]$created.InstanceID
        $expected+=$receipt
        $rollbackSet=$expected
        $removing=$false
        try {
            Confirm-ObservedNetwork
            if($old){
                $before=@(Confirm-ObservedRoutes $expected | Where-Object InterfaceIndex -eq $old.interface_index)
                Confirm-ObservedOwner
                $removing=$true
                try {Remove-NetRoute -InputObject $before[0] -Confirm:$false -ErrorAction Stop}
                catch {
                    # The cmdlet can fail after the old instance disappeared.
                    # Only exact readback can establish the commit point.
                    Confirm-ObservedOwner -Cleanup
                    $null=Confirm-ObservedRoutes @($receipt)
                }
                $expected=@($receipt)
                Confirm-ObservedNetwork -Committed
            }
        } catch {
            $failure=$_.Exception.Message
            try {
                Confirm-ObservedOwner -Cleanup
                Confirm-ObservedPort $winner
                # Never delete the replacement unless the original instance
                # still exists, even on late cancellation or a read error.
                $new=@(Confirm-ObservedRoutes $rollbackSet | Where-Object InterfaceIndex -eq $winner.index)
                Confirm-ObservedOwner -Cleanup
                Remove-NetRoute -InputObject $new[0] -Confirm:$false -ErrorAction Stop
            } catch {
                if($removing){$temporary.Remove($winner.index)}
                $failure+='; route rollback not confirmed'
            }
            throw $failure
        }
    }
    $receipt
}

$session=[IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($ScanMarker))
if([IO.Path]::GetFileName($ScanMarker) -cne 'session.json'){throw 'Unexpected scan marker'}
$directory=Join-Path $session 'network'
$cancelFile=Join-Path $session ('network-cancel-'+$ScanToken)
Confirm-ObservedReceiptPath $ResultFile
foreach($parent in $session,$directory){
    if((Get-Item -LiteralPath $parent).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Network directory cannot be a link'}
}
$lockFile=Join-Path $directory 'observed.lock'
$lock=[IO.FileStream]::new($lockFile,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None,4096,[IO.FileOptions]::DeleteOnClose)
try {
    $stream=[IO.File]::Open($ResultFile,'CreateNew','Write','None')
    try {
        $temporary=@{}
        try {$result=Invoke-ObservedSetup}
        catch {
            $message=$_.Exception.Message
            foreach($slot in @($temporary.Keys)){
                try {Remove-ObservedSource $slot}
                catch {$message+='; address rollback not confirmed'}
            }
            $result=@{ok=$false;error=$message;motors_started=$false}
        }
        $data=[Text.Encoding]::UTF8.GetBytes(($result|ConvertTo-Json -Compress))
        $stream.Write($data,0,$data.Length)
    } finally {$stream.Dispose()}
} finally {$lock.Dispose()}
