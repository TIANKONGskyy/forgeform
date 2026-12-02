#requires -Version 5.1
Add-Type -AssemblyName PresentationFramework
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stdout = Join-Path $logDir 'launcher.log'
$stderr = Join-Path $logDir 'launcher-error.log'
[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Title="铸想 ForgeForm" Width="700" Height="580" MinWidth="600" MinHeight="520" WindowStartupLocation="CenterScreen" Background="#0C1019" Foreground="#EDF1FA" FontFamily="Microsoft YaHei UI" ResizeMode="CanResize">
  <Grid Margin="32">
    <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/><RowDefinition Height="*"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
    <StackPanel Orientation="Horizontal" Margin="0,0,0,25">
      <Border Width="48" Height="48" CornerRadius="13" Background="#1A3036" BorderBrush="#6BAFA8" BorderThickness="1"><TextBlock Text="铸" Foreground="#9CE4DA" FontSize="26" FontWeight="Bold" HorizontalAlignment="Center" VerticalAlignment="Center"/></Border>
      <StackPanel Margin="14,0,0,0" VerticalAlignment="Center"><TextBlock Text="ZYKT 铸想" FontSize="23" FontWeight="SemiBold"/><TextBlock Text="FORGEFORM  /  ZYKT STUDIO" FontSize="10" Foreground="#AEBBCE"/></StackPanel>
    </StackPanel>
    <StackPanel Grid.Row="1" Margin="0,0,0,20"><TextBlock Name="Status" Text="正在准备创作空间" FontSize="21" FontWeight="SemiBold" TextWrapping="Wrap"/><TextBlock Name="Detail" Text="正在检查环境；首次使用可能需要下载运行组件，请保持网络连接。" Foreground="#B6C3D5" FontSize="14" Margin="0,9,0,0" TextWrapping="Wrap"/></StackPanel>
    <ProgressBar Grid.Row="2" Name="Progress" Height="6" IsIndeterminate="True" Foreground="#9CE4DA" Background="#273042" BorderThickness="0" Margin="0,0,0,22"/>
    <Border Grid.Row="3" Background="#141A27" BorderBrush="#273042" BorderThickness="1" CornerRadius="14" Padding="16"><Grid><Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="*"/></Grid.RowDefinitions><TextBlock Text="启动记录" Foreground="#DCE6F3" FontSize="14" FontWeight="SemiBold" Margin="0,0,0,10"/><TextBox Grid.Row="1" Name="Log" Background="#141A27" Foreground="#D7E1EF" FontFamily="Consolas, Microsoft YaHei UI" FontSize="13" IsReadOnly="True" TextWrapping="Wrap" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled" BorderThickness="0"/></Grid></Border>
    <Grid Grid.Row="4" Margin="0,18,0,0"><TextBlock Text="铸想 · 从想法，到可以触摸的实物" Foreground="#9DAEC2" FontSize="12" VerticalAlignment="Center"/><Button Name="Retry" Content="重新尝试" HorizontalAlignment="Right" MinWidth="110" Height="38" Background="#9CE4DA" Foreground="#0C1019" FontSize="14" FontWeight="SemiBold" BorderThickness="0" Visibility="Collapsed"/></Grid>
  </Grid>
</Window>
'@
$window = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xaml))
$iconPath = Join-Path $root 'docs\assets\icon.ico'
if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
    $window.Icon = [System.Windows.Media.Imaging.BitmapFrame]::Create([System.Uri]::new($iconPath))
}
$status = $window.FindName('Status')
$detail = $window.FindName('Detail')
$log = $window.FindName('Log')
$retry = $window.FindName('Retry')
$progress = $window.FindName('Progress')
# Update first, then launch. The update keeps user data (config / outputs /
# models / .venv) and never blocks startup: if it fails we just run the
# version that is already on disk.
function Invoke-Update {
    $bs = Join-Path $root 'tools\bootstrap.py'
    if (-not (Test-Path $bs)) { return }
    $py = 'python'
    $venvPy = Join-Path $root '.venv\Scripts\python.exe'
    if (Test-Path $venvPy) { $py = $venvPy }
    $status.Text = '正在检查更新'
    $progress.IsIndeterminate = $true
    try {
        $out = & $py $bs --auto-update 2>&1 | Out-String
        if (Test-Path $stdout) { Add-Content -Path $stdout -Value $out -Encoding UTF8 }
    } catch {
        if (Test-Path $stdout) { Add-Content -Path $stdout -Value ('update skipped: ' + $_.Exception.Message) -Encoding UTF8 }
    }
}

function Start-Launcher {
    Invoke-Update
    $script:proc = Start-Process powershell -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"'+(Join-Path $root 'start.ps1')+'"'),'-Desktop') -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    $retry.Visibility = 'Collapsed'
    $progress.IsIndeterminate = $true
    $status.Text = '正在准备创作空间'
    $detail.Text = '正在检查环境；首次使用可能需要下载运行组件，请保持网络连接。'
}
$retry.Add_Click({ Start-Launcher })
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(700)
$timer.Add_Tick({
    if (Test-Path $stdout) { $log.Text = (Get-Content $stdout -Tail 12 -ErrorAction SilentlyContinue) -join "`r`n"; $log.ScrollToEnd() }
    if ($log.Text -match 'ForgeForm Desktop:') { $timer.Stop(); $window.Close(); return }
    if ($script:proc.HasExited) {
        $progress.IsIndeterminate = $false
        $status.Text = '启动未完成'
        $detail.Text = '请查看下方记录，检查网络后点击“重新尝试”。'
        if (Test-Path $stderr) { $log.Text += "`r`n" + ((Get-Content $stderr -Tail 10 -ErrorAction SilentlyContinue) -join "`r`n") }
        $retry.Visibility = 'Visible'
    }
})
Start-Launcher
$timer.Start()
$window.Add_Closed({ $timer.Stop() })
$window.ShowDialog() | Out-Null
