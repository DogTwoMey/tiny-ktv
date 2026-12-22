#define Studio "{app}\Studio-" + RuntimeId
#define RuntimeUrl "https://github.com/DogTwoMey/tiny-ktv/releases/download/v" + StudioVersion + "/" + RuntimeName

[Setup]
SourceDir={#BuildDir}
AppName=tiny-ktv Studio
AppVersion={#StudioVersion}
VersionInfoVersion={#VersionNumber}
AppId=tiny-ktv.Studio
DefaultDirName={localappdata}\Programs\tiny-ktv
#ifdef Signed
SignTool=studio
SignedUninstaller=yes
#endif
OutputBaseFilename=tiny-ktv-Studio-{#StudioVersion}-win-x64-setup
PrivilegesRequired=lowest
SetupArchitecture=x64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
AllowNoIcons=yes
AppMutex=tiny-ktv.Studio.Running
CloseApplications=no
Compression=lzma2
SolidCompression=yes
ArchiveExtraction=auto

[Languages]
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Messages]
zh.SetupAppRunningError=请在工作室设置中停止服务，然后重试。仅关闭浏览器不会停止服务。
zh.UninstallAppRunningError=请先在工作室设置中停止服务，再卸载。

zh.ReadyLabel1=首次安装需要下载含 CUDA 的运行库（约 {#DownloadMiB} MiB）。已安装且校验通过的运行库会直接复用。模型在使用对应功能时按需下载。
en.ReadyLabel1=The CUDA runtime ({#DownloadMiB} MiB) is required. Verified installations will reuse it. Models are downloaded on demand.

[CustomMessages]
zh.Missing=运行库不完整，请重新安装。也可以将同版运行库放到安装器旁重试。
en.Missing=The runtime is incomplete. Retry with the matching runtime archive next to the installer.
zh.Verify=正在校验本地运行库…
en.Verify=Verifying the installed runtime...

[Files]
Source: "runtime.sha256"; Flags: dontcopy
Source: "{src}\{#RuntimeName}"; DestDir: "{#Studio}"; Hash: "{#RuntimeHash}"; ExternalSize: {#RuntimeBytes}; Flags: external extractarchive recursesubdirs ignoreversion; Check: NeedRuntime(True)
Source: "{#RuntimeUrl}"; DestName: "{#RuntimeName}"; DestDir: "{#Studio}"; Hash: "{#RuntimeHash}"; ExternalSize: {#RuntimeBytes}; Flags: external download extractarchive recursesubdirs ignoreversion; Check: NeedRuntime(False)
Source: "{#Bundle}\*"; Excludes: "\runtime"; DestDir: "{#Studio}"; Flags: recursesubdirs ignoreversion
Source: "start.cmd"; DestDir: "{app}"; Flags: ignoreversion; BeforeInstall: RequireRuntime

[Icons]
Name: "{autoprograms}\tiny-ktv Studio"; Filename: "{app}\start.cmd"; WorkingDir: "{app}"

[Code]
var
  CheckedDir: String;
  ReuseRuntime, LocalArchive: Boolean;
  Progress: TOutputProgressWizardPage;

procedure InitializeWizard;
begin
  Progress := CreateOutputProgressPage(CustomMessage('Verify'), '');
end;

function VerifyRuntime(const Dir: String): Boolean;
var
  Entries: TArrayOfString;
  I: Integer;
  Filename: String;
begin
  Result := False;
  if not FileExists(Dir + '\runtime\python\python.exe') then exit;
  Progress.Show;
  try
    if not FileExists(ExpandConstant('{tmp}\runtime.sha256')) then
      ExtractTemporaryFile('runtime.sha256');
    if not LoadStringsFromFile(ExpandConstant('{tmp}\runtime.sha256'), Entries) then exit;
    if GetArrayLength(Entries) = 0 then exit;
    for I := 0 to GetArrayLength(Entries) - 1 do begin
      if I mod 100 = 0 then Progress.SetProgress(I, GetArrayLength(Entries));
      Filename := Dir + '\' + Copy(Entries[I], 67, MaxInt);
      if not FileExists(Filename) then exit;
      if CompareText(GetSHA256OfFile(Filename), Copy(Entries[I], 1, 64)) <> 0 then exit;
    end;
    Result := True;
    Log('Verified Studio runtime: {#RuntimeId}');
  finally
    Progress.Hide;
  end;
end;

procedure RequireRuntime;
begin
  if not ReuseRuntime then
    if not VerifyRuntime(ExpandConstant('{#Studio}')) then
      RaiseException(CustomMessage('Missing'));
end;

function NeedRuntime(Local: Boolean): Boolean;
var
  Dir: String;
begin
  Dir := ExpandConstant('{#Studio}');
  if CheckedDir <> Dir then begin
    ReuseRuntime := VerifyRuntime(Dir);
    LocalArchive := FileExists(ExpandConstant('{src}\{#RuntimeName}'));
    CheckedDir := Dir;
  end;
  Result := (not ReuseRuntime) and (Local = LocalArchive);
end;
