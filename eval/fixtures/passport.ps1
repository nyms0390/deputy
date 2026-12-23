# A small program of our own, in Windows' own controls: one record whose boxes are narrower than what they hold.
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object Windows.Forms.Form
$form.Text = 'Device passport'
$form.ClientSize = New-Object Drawing.Size(360, 330)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedSingle'
$form.MaximizeBox = $false
$fields = @(
    @('Serial number', 'SN-80BO-Q0I1-5S2Z-B8D0-G6C6-1I7T-O0Q8'),
    @('Mainboard', 'MB-5S5I-1T7I-0OD0-8B3E-2Z7Z-Q0OQ-66G8'),
    @('Firmware', 'FW-O0D8-I1L1-S52Z-6GCB-8B80-T7I1-0QO5'),
    @('Calibration', 'CA-2Z2S-B88B-1II1-0DO0-G66C-5SS5-QO0D'),
    @('Battery', 'BT-7T1I-D0OQ-3E8B-Z22Z-S5S8-0O0O-C6G6'),
    @('Sensor head', 'SH-G6G0-8BB8-O0O0-1L1I-2S5Z-D0Q0-7I1T'),
    @('Licence', 'LC-1I1L-5SZ2-Q0Q0-B83E-OD0O-66GC-I7T1'),
    @('Service seal', 'SS-0OQ0-Z2S5-I1I7-8B8D-C6G0-1T1I-E3B8')
)
$top = 20
foreach ($field in $fields) {
    $label = New-Object Windows.Forms.Label
    $label.Text = $field[0]
    $label.SetBounds(20, ($top + 3), 120, 20)
    $box = New-Object Windows.Forms.TextBox
    $box.Text = $field[1]
    $box.ReadOnly = $true
    $box.AccessibleName = $field[0]
    $box.SetBounds(150, $top, 130, 22)
    $form.Controls.AddRange(@($label, $box))
    $top += 36
}
$form.Add_Shown({ $form.TopMost = $true; $form.Activate(); $form.TopMost = $false })
# A program started hidden, as this one's console is, has its first window hidden too: only its second showing counts.
$form.Show(); $form.Hide()
[void]$form.ShowDialog()
