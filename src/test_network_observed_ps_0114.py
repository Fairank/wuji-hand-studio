"""Windows observed-address transactions, with all system and transport calls simulated."""
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest

SHELL = shutil.which('powershell.exe') or shutil.which('pwsh')
HELPER = Path(__file__).with_name('network_observed.ps1')
# The helper is copied into a temporary directory with a dummy native library.
# Never load the real network_auto_address.ps1 or discover actual interfaces.
SCRIPT = r"""
$ErrorActionPreference='Stop'
Import-Module Microsoft.PowerShell.Management
Import-Module Microsoft.PowerShell.Utility
$PSModuleAutoLoadingPreference='None'
$root=Join-Path $PSScriptRoot 'network'
$marker=Join-Path $PSScriptRoot 'session.json'
$token='2'*32
$cancel=Join-Path $PSScriptRoot ('network-cancel-'+$token)
$first='aaaaaaaa-1111-1111-1111-111111111111'
$next='bbbbbbbb-2222-2222-2222-222222222222'
$start='130945000000000000'
$target='192.168.2.101'
function Get-Process { param($Id,$ErrorAction)
    if($Id -ne 51){throw 'unknown owner'}
    [pscustomobject]@{StartTime=[DateTime]::FromFileTimeUtc([long]$start)}
}
function Get-CimInstance {param($ClassName,$Property,$ErrorAction)
    if($ClassName -ne 'Win32_OperatingSystem' -or $Property -ne 'LastBootUpTime'){throw 'unexpected system query'}
    $boot=[DateTime]::FromFileTimeUtc([long]$start-1000000)
    if($case -eq 'reboot' -and $global:winner -eq 52){$boot=$boot.AddDays(1)}
    [pscustomobject]@{LastBootUpTime=$boot}
}
function Get-NetAdapter { param([switch]$Physical,[switch]$IncludeHidden,$ErrorAction)
    $guid=if($case -eq 'replacement' -and $global:probes){$first}else{$next}
    [pscustomobject]@{ifIndex=31;InterfaceType=6;InterfaceGuid=$first;Status='Up'}
    if($two){[pscustomobject]@{ifIndex=52;InterfaceType=6;InterfaceGuid=$guid;Status='Up'}}
    if($case -eq 'newdock' -and $global:probes){[pscustomobject]@{ifIndex=71;InterfaceType=6;InterfaceGuid='cccccccc-2222-2222-2222-222222222222';Status='Up'}}
}
function Get-DnsClientServerAddress { param($InterfaceIndex,$AddressFamily,$ErrorAction)
    if($case -eq 'dns'){[pscustomobject]@{InterfaceIndex=31;ServerAddresses=@('192.168.0.1')}}
}
function New-FakeAddress($i,$ip,$state='Preferred',$len=24) {
    [pscustomobject]@{IPAddress=$ip;AddressState=$state;InterfaceIndex=$i;PrefixLength=$len;PrefixOrigin='Manual';SkipAsSource=$false}
}
function Get-NetIPAddress { param($InterfaceIndex,$AddressFamily,$PolicyStore,$ErrorAction)
    if($AddressFamily -eq 'IPv6'){return}
    if($case -ne 'blank'){New-FakeAddress 31 '192.168.1.51'}
    if($case -eq 'foreign'){New-FakeAddress 31 '10.32.5.1'}
    if($case -eq 'overlap'){New-FakeAddress 19 '192.168.2.58'}
    if($case -eq 'changed' -and $global:probes){New-FakeAddress 31 '192.168.33.91'}
    if($case -eq 'collision' -and $PolicyStore -eq 'PersistentStore'){New-FakeAddress 19 '192.168.2.51'}
    if($case -eq 'local'){New-FakeAddress 31 $target}
    if($move -or $case -in 'prepared','afteradd','staleowner','lateconflict','lateanswer','latecable'){New-FakeAddress 31 '192.168.2.51'}
    if($two -and $case -ne 'bothblank'){New-FakeAddress 52 '192.168.2.52'}
    if($PolicyStore -eq 'ActiveStore'){
        foreach($i in $global:temps.Keys){
            $state=if($case -eq 'duplicate'){'Duplicate'}else{'Preferred'}
            New-FakeAddress $i $global:temps[$i] $state
        }
    }
}
function Add-WujiTemporaryAddress {param($InterfaceIndex,$Address)
    if($global:temps.ContainsKey($InterfaceIndex)){throw 'duplicate add'}
    $global:temps[$InterfaceIndex]=$Address
    $global:calls+="add:$InterfaceIndex"
    return 900+$InterfaceIndex
}
function Remove-WujiTemporaryAddress {param($Context)
    $i=$Context-900
    if(!$global:temps.ContainsKey($i)){throw 'removing other address'}
    $global:calls+="undo:$i"
    $global:temps.Remove($i)
}
function Resolve-WujiNeighbor {param($InterfaceIndex,$Source,$Target)
    if($Target -ne $target -or ($InterfaceIndex -eq 31 -and $Source -ne '192.168.2.51') -or
       ($InterfaceIndex -eq 52 -and $Source -ne '192.168.2.52')){throw 'unexpected resolution'}
    $global:probes++
    if($case -eq 'cancel'){[IO.File]::WriteAllText($cancel,'')}
    if($case -eq 'absent'){return}
    if($case -eq 'lateanswer' -and $global:probes -ge 3){return '02-01-01-01-01-01'}
    if($case -eq 'latecable' -and $global:probes -gt 2 -and $InterfaceIndex -eq 52){return '02-01-01-01-01-02'}
    if($case -eq 'twoanswers' -or $InterfaceIndex -eq $global:winner){'02-0A-03-04-05-06'}
}
function New-FakeRoute($idx,$name){
    [pscustomobject]@{DestinationPrefix="$target/32";InterfaceIndex=$idx;RouteMetric=5;Protocol='NetMgmt';Publish='No';NextHop='0.0.0.0';InstanceID=$name}
}
function Get-NetRoute { param($AddressFamily,$PolicyStore,$ErrorAction)
    if($case -eq 'gateway'){[pscustomobject]@{DestinationPrefix='0.0.0.0/0';InterfaceIndex=31}}
    if($case -eq 'vpn'){[pscustomobject]@{DestinationPrefix='192.168.0.0/16';InterfaceIndex=78;NextHop='10.3.4.1'}}
    if($case -eq 'persistent' -and $PolicyStore -eq 'PersistentStore'){New-FakeRoute 52 'external'}
    if($case -eq 'lateconflict' -and $global:routes.Count -and $PolicyStore -eq 'PersistentStore'){New-FakeRoute 52 'other'}
    if($PolicyStore -eq 'ActiveStore'){$global:routes}
}
function New-NetRoute {param($DestinationPrefix,$InterfaceIndex,$NextHop,$RouteMetric,$PolicyStore,$ErrorAction)
    if($PolicyStore -ne 'ActiveStore' -or $DestinationPrefix -ne "$target/32" -or $NextHop -ne '0.0.0.0' -or $RouteMetric -ne 5){throw 'unsafe route write'}
    $global:calls+="route:$InterfaceIndex"
    $row=New-FakeRoute $InterfaceIndex "fake-$InterfaceIndex"
    $global:routes+=$row
    if($case -eq 'afteradd' -or ($case -eq 'cancelmove' -and $InterfaceIndex -eq 52)){[IO.File]::WriteAllText($cancel,'')}
    if($case -eq 'staleowner'){[IO.File]::WriteAllText($marker,'{}')}
    return $row
}
function Remove-NetRoute {param($InputObject,[switch]$Confirm,$ErrorAction)
    if($InputObject.InstanceID -notlike 'fake-*'){throw 'external route removal'}
    $global:calls+="remove:$($InputObject.InterfaceIndex)"
    if($case -eq 'notremoved' -and $InputObject.InterfaceIndex -eq 31){throw 'failed before deletion'}
    $global:routes=@($global:routes|Where-Object {$_.InstanceID -ne $InputObject.InstanceID})
    if($InputObject.InterfaceIndex -eq 31){
        if($case -eq 'cancelledafterdelete'){[IO.File]::WriteAllText($cancel,'')}
        if($case -eq 'deletedwitherror'){throw 'late failure after deletion'}
        if($case -eq 'replacedafterdelete'){[IO.File]::WriteAllText($marker,'{}')}
    }
}
$cases=@('blank','single','prepared','bothblank','twoanswers','absent','duplicate','cancel','afteradd','foreign','gateway',
         'dns','overlap','replacement','collision','local','persistent','swap','forged','external','staleowner','lateconflict',
         'expired','wrongnet','omitted','badtarget','changed','vpn','oldformat','lateanswer','latecable','repeat','newdock',
         'cancelmove','malformed','cancelstart','locked','past','future','reboot','cancelledafterdelete',
         'deletedwitherror','notremoved','replacedafterdelete','badpid','pidreused')
if($args -contains 'reverse'){[array]::Reverse($cases)}
foreach($case in $cases){
    $move=$case -in 'swap','forged','oldformat','repeat','cancelmove','reboot','cancelledafterdelete','deletedwitherror','notremoved','replacedafterdelete'
    $two=$move -or $case -in 'bothblank','twoanswers','afteradd','replacement','external','staleowner','lateconflict','omitted','lateanswer','latecable'
    $global:temps=@{};$global:routes=@();$global:calls=@();$global:winner=31;$global:probes=0
    if($case -eq 'external'){$global:routes+=New-FakeRoute 52 'external'}
    [IO.File]::Delete($cancel)
    $epoch=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    if($case -eq 'expired'){$epoch-=1000}
    $scan=@{token=$token;kind='scan';pid=51;start=$start;created=$epoch}
    if($case -eq 'malformed'){$scan.token=@($token,$token)}
    if($case -eq 'badpid'){$scan.pid='51'}
    if($case -eq 'pidreused'){$scan.start=([long]$start+1).ToString()}
    if($case -eq 'cancelstart'){[IO.File]::WriteAllText($cancel,'')}
    if($case -eq 'locked'){[IO.File]::WriteAllText((Join-Path $root 'observed.lock'),'hold')}
    [IO.File]::WriteAllText($marker,($scan|ConvertTo-Json))
    $docks="$first,31,192.168.2.51"
    if($two -and $case -ne 'omitted'){$docks+=";$next,52,192.168.2.52"}
    if($case -eq 'wrongnet'){$docks="$first,31,192.168.3.51"}
    $params=@{ScanMarker=$marker;ScanToken=$token;DeviceAddress=$target;Adapters=$docks;ValidUntil=($epoch+30).ToString()}
    if($case -eq 'past'){$params.ValidUntil=($epoch-1).ToString()}
    if($case -eq 'future'){$params.ValidUntil=($epoch+240).ToString()}
    if($case -eq 'badtarget'){$params.DeviceAddress='192.168.2.255'}
    $attempts=if($move){2}else{1}
    for($k=0;$k -lt $attempts;$k++){
        if($k){
            $params.PreviousReceiptPath=$params.ResultFile
            if($case -ne 'repeat'){$global:winner=52}
            if($case -eq 'forged' -and $global:routes.Count){$global:routes[0].InstanceID='external'}
            if($case -eq 'oldformat'){
                $copy=Get-Content -LiteralPath $params.ResultFile -Raw|ConvertFrom-Json
                $copy.PSObject.Properties.Remove('kind')
                [IO.File]::WriteAllText($params.ResultFile,($copy|ConvertTo-Json))
            }
        }
        $params.ResultFile=Join-Path $root ('observed-'+[Guid]::NewGuid().ToString('N')+'.json')
        try {
            & (Join-Path $PSScriptRoot 'network_observed.ps1') @params
            $res=Get-Content -LiteralPath $params.ResultFile -Raw|ConvertFrom-Json
        } catch {$res=@{ok=$false;error=$_.Exception.Message;where=$_.ScriptStackTrace}}
    }
    @{case=$case;result=$res;calls=$global:calls;routes=$global:routes;probes=$global:probes}|ConvertTo-Json -Depth 5 -Compress
    if($case -eq 'locked'){[IO.File]::Delete((Join-Path $root 'observed.lock'))}
}
"""


@unittest.skipUnless(SHELL, 'PowerShell unavailable')
class ObservedNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix='observed-mock-') as folder:
            tmp = Path(folder)
            (tmp/'network').mkdir()
            shutil.copyfile(HELPER, tmp/HELPER.name)
            common = HELPER.with_name('network_auto_address.ps1').read_text(encoding='utf-8-sig')
            pure = ''
            for name in ('Get-WujiAutomaticAddresses','Test-WujiOnLink'):
                body = common.split('function '+name+'(',1)[1].split('\n}',1)[0]
                pure += 'function '+name+'('+body+'\n}\n'
            (tmp/'network_auto_address.ps1').write_text(pure,encoding='utf-8-sig')
            (tmp/'simulation.ps1').write_text(SCRIPT, encoding='utf-8-sig')
            process = subprocess.run([SHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                      '-File', str(tmp/'simulation.ps1')], capture_output=True, timeout=35)
            if process.returncode:
                raise AssertionError(process.stderr.decode('utf8', 'replace'))
            rows = (json.loads(line) for line in process.stdout.decode('utf-8-sig').splitlines())
            cls.results = {row['case']: row for row in rows}

    def test_select_only_verified_adapter(self):
        for name, calls in [('single',['add:31']),('blank',['add:31']),('prepared',[]),
                            ('bothblank',['add:31','add:52','undo:52'])]:
            with self.subTest(name=name):
                info = self.results[name]
                self.assertTrue(info['result']['ok'],info)
                self.assertEqual(info['calls'],calls)
                self.assertEqual(info['result']['interface_index'],31)
                self.assertIsNone(info['result']['route'])

    def test_no_devices_or_ambiguous_docks(self):
        for case in ('twoanswers','absent','duplicate','cancel','replacement','changed','newdock'):
            row = self.results[case]
            self.assertFalse(row['result']['ok'],row)
            self.assertEqual(row['calls'],['add:31','undo:31'],row)

    def test_guard_before_writing(self):
        for case in ('foreign','gateway','dns','overlap','collision','local','persistent',
                     'external','expired','wrongnet','omitted','badtarget','vpn','lateanswer','latecable',
                     'malformed','cancelstart','locked','past','future','badpid','pidreused'):
            row = self.results[case]
            self.assertFalse(row['result']['ok'],row)
            self.assertEqual(row['calls'],[],row)

    def test_active_route_ownership(self):
        switched = self.results['swap']
        self.assertTrue(switched['result']['ok'],switched)
        self.assertEqual(switched['calls'],['route:31','route:52','remove:31'])
        self.assertEqual(switched['routes'][0]['InterfaceIndex'],52)
        for case in ('forged','oldformat','reboot'):
            self.assertEqual(self.results[case]['calls'],['route:31'])
            self.assertFalse(self.results[case]['result']['ok'])
        self.assertTrue(self.results['repeat']['result']['ok'])
        self.assertEqual(self.results['repeat']['calls'],['route:31'])

    def test_cancel_and_replacement_after_creation(self):
        self.assertEqual(self.results['afteradd']['calls'],['route:31','remove:31'])
        self.assertEqual(self.results['cancelmove']['calls'],['route:31','route:52','remove:52'])
        self.assertEqual(self.results['cancelmove']['routes'][0]['InterfaceIndex'],31)
        self.assertEqual(self.results['staleowner']['calls'],['route:31'])
        for case in ('afteradd','staleowner','lateconflict'):
            self.assertFalse(self.results[case]['result']['ok'])

    def test_migration_commit_and_late_cancel(self):
        for case in ('cancelledafterdelete','deletedwitherror','notremoved','replacedafterdelete'):
            with self.subTest(case=case):
                row = self.results[case]
                self.assertEqual([r['InterfaceIndex'] for r in row['routes']],
                                 [31] if case=='notremoved' else [52],row)
                self.assertEqual(row['result']['ok'],case in ('cancelledafterdelete','deletedwitherror'),row)
                if row['result']['ok']:
                    self.assertEqual(row['result']['route_instance'],'fake-52')
