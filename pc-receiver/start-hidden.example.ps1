# Windows: register a logon task that runs the receiver hidden
# (pythonw has no console window, so nothing shows in the terminal).
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$action = New-ScheduledTaskAction -Execute "pythonw.exe" -Argument "`"$dir\receiver.py`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn
Register-ScheduledTask -TaskName "discord-ai-presence-pc-receiver" -Action $action -Trigger $trigger -Force
