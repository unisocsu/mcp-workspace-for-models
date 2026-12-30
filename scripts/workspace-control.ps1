$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$requestPath = Join-Path $env:RUNNER_TEMP 'workspace-save-request.flag'
$statusPath = Join-Path $env:RUNNER_TEMP 'workspace-save-status.txt'

$form = New-Object System.Windows.Forms.Form
$form.Text = 'Workspace control'
$form.StartPosition = 'CenterScreen'
$form.Size = New-Object System.Drawing.Size(430, 230)
$form.MinimumSize = $form.Size
$form.MaximizeBox = $false
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
$form.TopMost = $true

$title = New-Object System.Windows.Forms.Label
$title.Text = 'שמירת סביבת העבודה'
$title.Font = New-Object System.Drawing.Font('Segoe UI', 15, [System.Drawing.FontStyle]::Bold)
$title.AutoSize = $true
$title.Location = New-Object System.Drawing.Point(18, 18)
$form.Controls.Add($title)

$description = New-Object System.Windows.Forms.Label
$description.Text = 'הכפתור ישמור את פרופיל Chrome ואת זהות Chrome Remote Desktop באופן מוצפן, ואז יסיים את ה-Workflow בצורה מסודרת.'
$description.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$description.Location = New-Object System.Drawing.Point(20, 58)
$description.Size = New-Object System.Drawing.Size(375, 48)
$form.Controls.Add($description)

$saveButton = New-Object System.Windows.Forms.Button
$saveButton.Text = 'שמור הכול וסיים את ה-Workflow'
$saveButton.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold)
$saveButton.Location = New-Object System.Drawing.Point(20, 118)
$saveButton.Size = New-Object System.Drawing.Size(375, 38)
$saveButton.BackColor = [System.Drawing.Color]::FromArgb(30, 115, 75)
$saveButton.ForeColor = [System.Drawing.Color]::White
$saveButton.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
$form.Controls.Add($saveButton)

$statusLabel = New-Object System.Windows.Forms.Label
$statusLabel.Text = 'מוכן. סביבת העבודה פעילה.'
$statusLabel.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$statusLabel.Location = New-Object System.Drawing.Point(20, 168)
$statusLabel.Size = New-Object System.Drawing.Size(375, 24)
$form.Controls.Add($statusLabel)

$saveButton.Add_Click({
  if (Test-Path $requestPath) {
    $statusLabel.Text = 'בקשת השמירה כבר נשלחה. ממתין לסיום...'
    $saveButton.Enabled = $false
    return
  }

  $answer = [System.Windows.Forms.MessageBox]::Show(
    'לשמור את סביבת העבודה ולסיים את הריצה הנוכחית?',
    'אישור שמירה וסיום',
    [System.Windows.Forms.MessageBoxButtons]::YesNo,
    [System.Windows.Forms.MessageBoxIcon]::Question
  )
  if ($answer -ne [System.Windows.Forms.DialogResult]::Yes) { return }

  Set-Content -LiteralPath $requestPath -Value 'save-and-exit' -Encoding ASCII
  $saveButton.Enabled = $false
  $statusLabel.Text = 'בקשת סיום נשלחה. שומר כעת את הפרופיל...'
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 2000
$timer.Add_Tick({
  if (Test-Path $statusPath) {
    try {
      $message = (Get-Content -LiteralPath $statusPath -Raw -ErrorAction Stop).Trim()
      if ($message) {
        $statusLabel.Text = $message
        if ($message.StartsWith('SAVED:')) {
          $statusLabel.ForeColor = [System.Drawing.Color]::DarkGreen
          $timer.Stop()
        } elseif ($message.StartsWith('FAILED:') -or $message.StartsWith('PARTIAL:')) {
          $statusLabel.ForeColor = [System.Drawing.Color]::DarkRed
          $timer.Stop()
        }
      }
    } catch {
      $statusLabel.Text = 'ממתין לעדכון מצב השמירה...'
    }
  }
})
$timer.Start()

[void]$form.ShowDialog()
$timer.Stop()
$timer.Dispose()
$form.Dispose()
