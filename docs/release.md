# Windows 版本发布与回退

本项目通过 Git 标签触发构建，通过 GitHub Releases 向 Windows x64 用户分发安装程序。以下命令在项目根目录的 PowerShell 中执行。开发者负责配置仓库与签名，用户只需运行对应版本的安装包。

## 首次建立发布仓库

1. 安装 Git 和 GitHub CLI，在本机用维护者账户登录。浏览器完成授权后，确认命令显示的账户和主机。

   ```powershell
   gh auth login --hostname github.com --git-protocol https --web
   gh auth status --hostname github.com
   gh auth setup-git
   ```

2. 指定公开发布地址。个人仓库可采用下例，将仓库名改成实际名称。组织仓库请将 `$owner` 设为组织名。客户端匿名读取 Releases，安装者无需登录 GitHub。

   ```powershell
   $owner = gh api user --jq .login
   $repo = "$owner/OriginPlotStudio"
   git status --short
   git remote -v
   ```

3. **新建仓库**时执行 `gh repo create $repo --public --source . --remote origin`。**使用既有仓库**时，执行 `gh repo view $repo --json nameWithOwner,visibility,url` 核对身份与可见性。若本地尚无 `origin`，用 `git remote add origin "https://github.com/$repo.git"` 关联。最后用 `git remote get-url origin` 核对推送目的地。

4. 首次推送前核对提交清单。随源代码分发的是 `studio_engine/release_templates/` 中的六份合成模板和 `studio_engine/release_template_manifest.json`。本地 `studio_engine/templates/` 中的实验模板、实验数据及签名私钥应留在开发机上。可用 `git diff --cached --name-only` 核对将要提交的文件。需要重新生成合成模板时，在装有 Origin 的开发机上运行 `.\.venv\Scripts\python.exe scripts/build-release-templates.py` 并审阅六份工程和清单的变动。

## 首次设置发布签名

更新客户端通过内嵌的 Ed25519 公钥验证发布清单。清单把版本、仓库、平台、安装包名称、大小及 SHA-256 绑定在一起。首个正式分发的安装包就需要包含正确的仓库名和公钥，后续版本沿用同一对密钥。这项签名用于应用内更新校验。Windows 界面显示的发布者身份由单独的 Authenticode 证书决定。

1. 先建立下文的 Python 虚拟环境并安装 `requirements.txt`。在仓库以外、仅维护者可访问的位置生成密钥。以下示例只在首次建仓时执行一次。

   ```powershell
   $keyDirectory = Join-Path $env:USERPROFILE '.origin-plot-studio-signing'
   New-Item -ItemType Directory -Force -Path $keyDirectory | Out-Null
   $keyFile = Join-Path $keyDirectory 'release-signing.key'
   .\.venv\Scripts\python.exe packaging/sign_release.py generate-key --private-key-file $keyFile
   ```

2. 把脚本显示的 **公钥** 填入根目录 `version.json` 的 `public_key`，把上面的 `OWNER/REPO` 实际值填入 `repository`。公钥是原始 32 字节 Ed25519 公钥的 Base64 编码。用 Git 保存这两项公开配置，确保首个正式安装包能找到后续发布。

3. 通过已认证的 CLI 将私钥文件内容从标准输入交给 GitHub Actions。命令回显仅显示 secret 名称。保存好独立的密钥备份，供后续签发及恢复使用。

   ```powershell
   Get-Content -Raw -LiteralPath $keyFile | gh secret set ORIGIN_UPDATE_SIGNING_KEY --repo $repo
   gh secret list --repo $repo
   ```

4. 在仓库的 **Settings → Actions → General** 确认已启用 Actions，且仓库策略允许标签发布任务创建 Releases。日常 CI 使用只读权限，发布任务需要 `contents: write`。维护者通过 `gh auth login` 授权，本地凭据和发布私钥均只用于维护流程。[GitHub CLI 创建仓库](https://cli.github.com/manual/gh_repo_create) · [GitHub CLI 设置 Actions Secret](https://cli.github.com/manual/gh_secret_set)

## 版本与更新日志

版本唯一来源是根目录 `version.json` 的 `version`。修复问题增加补丁号，例如 `1.0.1`；兼容的新功能增加次版本号，例如 `1.1.0`；引入不兼容变更增加主版本号。测试版可用 `1.1.0-beta.1`、`1.1.0-beta.2`。正式通道只接收正式版，测试通道也可接收高于当前版本的正式版。

在 `CHANGELOG.md` 把本次发布内容从 `Unreleased` 移到对应版本章，例如 `## [1.0.1] - 2026-11-28`，日期改为实际发布日期。记录用户看到的行为变化，以及任何会影响已有文件或需要迁移的变更。每个已发布版本有唯一的提交和标签，修正已发布版本时使用新版本号。

## 在本机复现 Windows 构建

开发环境使用 64 位 Windows、Rust stable 的 x64 MSVC 工具链、Python 3.12、Node.js 24、pnpm 和 Windows .NET Framework x64 编译器。下列步骤从项目根目录生成便携 EXE 和安装包。普通构建使用已提交的合成模板，绘图和用户界面实机验收另需本机 Origin 和 WebView2 Runtime。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
pnpm --dir ui install --frozen-lockfile
pnpm --dir ui build
.\native\build.ps1
.\packaging\build_update_helper.ps1
rustup toolchain install stable --profile minimal --target x86_64-pc-windows-msvc
cargo +stable test --locked --manifest-path rust-core/Cargo.toml --target x86_64-pc-windows-msvc
cargo +stable build --locked --release --manifest-path rust-core/Cargo.toml --target x86_64-pc-windows-msvc
$env:ORIGIN_STUDIO_RUST_CORE = (Resolve-Path 'rust-core/target/x86_64-pc-windows-msvc/release/origin_studio_core.dll').Path
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm OriginPlotStudio.spec
.\packaging\build_installer.ps1
```

`dist/OriginPlotStudio.exe` 是便携程序。默认安装包产物在 `release-dist/OriginPlotStudio-<版本>-x64.exe`。安装包脚本检查 EXE 内嵌的版本号，并获取和校验固定版本的 Inno Setup 编译器。原生窗口构建脚本同样校验 WebView2 SDK 下载内容。

`ORIGIN_STUDIO_RUST_CORE` 用于从源码测试和打包时选择计算库。打包程序包含 DLL，用户启动前无需配置环境变量。用 Rust 计算库实机验收时，可运行 `.\.venv\Scripts\python.exe scripts/verify-release-templates.py build/release-qa`，核对七种内置模式的 Origin 工程与 PNG。

如需在维护机演练清单签名，可在本机安装包构建成功后执行以下命令。脚本核对标签、仓库地址及公私钥是否匹配，读取已生成安装包的字节数和 SHA-256，随后在同一目录写入清单和签名。命令只生成本地文件。

```powershell
$version = (Get-Content -Raw -Encoding utf8 version.json | ConvertFrom-Json).version
$keyFile = Join-Path $env:USERPROFILE '.origin-plot-studio-signing\release-signing.key'
try {
    $env:ORIGIN_UPDATE_SIGNING_KEY = (Get-Content -Raw -LiteralPath $keyFile).Trim()
    .\.venv\Scripts\python.exe packaging/sign_release.py sign --tag "v$version"
    if ($LASTEXITCODE -ne 0) { throw '更新清单签名失败' }
} finally {
    Remove-Item Env:\ORIGIN_UPDATE_SIGNING_KEY -ErrorAction SilentlyContinue
}
```

如需在应用内验证本版发布说明，可在 `sign` 命令加上 `--notes-file` 和本版发布说明的 UTF-8 文件路径。该文件应只含本版内容，最长 8192 个 UTF-8 字节。

## 使用 GitHub Actions 发布

每次软件版本更新都走本节流程。以 GitHub Releases 中对应版本及资产发布完成作为交付检查。

在 `main` 上提交已审阅的源码、发布配置和本版更新日志，然后推送分支。首次提交仓库内容时，应先用 `git status --short`、`git diff --cached --name-only` 核对进入版本管理的文件。后续只修改版本和日志的示例如下。

```powershell
$version = (Get-Content -Raw -Encoding utf8 version.json | ConvertFrom-Json).version
$tag = "v$version"
git add -- version.json CHANGELOG.md
git diff --cached --stat
git commit -m "Release $tag"
git push -u origin main
```

通过 PR 或手动触发 Windows 构建可先检查同一提交。手动运行时，工作流需已存在于 GitHub 默认分支。用运行列表中的数字 ID 查看对应检查结果。[GitHub CLI 手动触发工作流](https://cli.github.com/manual/gh_workflow_run) · [等待指定运行](https://cli.github.com/manual/gh_run_watch)

```powershell
gh workflow run windows-release.yml --repo $repo --ref main
gh run list --workflow windows-release.yml --repo $repo --limit 5
$runId = Read-Host '输入本次构建的运行 ID'
gh run watch $runId --repo $repo --exit-status
```

正式对外分发时，将标签指向刚完成验证的提交。标签名须与该提交中的版本相符；例如版本 `1.1.0-beta.1` 使用 `v1.1.0-beta.1`。推送该标签会触发签名和 GitHub Release 发布。

```powershell
git tag -a $tag -m "Release $tag"
git push origin $tag
gh run list --workflow windows-release.yml --repo $repo --event push --limit 5
$publishId = Read-Host '输入这个标签对应的发布运行 ID'
gh run watch $publishId --repo $repo --exit-status
gh release view $tag --repo $repo --json tagName,isDraft,isPrerelease,publishedAt,assets,url
```

检查正式/预发布标记与版本后缀一致，并确认下载资产中包含本版安装程序、`origin-plot-studio-update.json` 和 `origin-plot-studio-update.sig`。在另一台机器用下列命令下载并比对安装包大小及摘要。客户端还会使用自身内嵌公钥验证清单签名。如果 Actions 失败，可用 `gh run view $publishId --repo $repo --log-failed` 定位失败步骤。

```powershell
$checkDir = Join-Path ([IO.Path]::GetTempPath()) ("OriginRelease-" + [guid]::NewGuid())
gh release download $tag --repo $repo --dir $checkDir
$manifest = Get-Content -Raw -Encoding utf8 (Join-Path $checkDir 'origin-plot-studio-update.json') | ConvertFrom-Json
$setup = Get-Item -LiteralPath (Join-Path $checkDir "OriginPlotStudio-$version-x64.exe")
if ($manifest.version -ne $version -or $manifest.asset -ne $setup.Name -or
    $setup.Length -ne $manifest.size -or (Get-FileHash -LiteralPath $setup.FullName -Algorithm SHA256).Hash -ne $manifest.sha256) {
    throw '发布资产与更新清单不一致'
}
```

## 首次安装与升级验收

从目标 Release 下载形如 `OriginPlotStudio-1.0.0-x64.exe` 的安装包，双击后按提示安装。从开始菜单打开 **Origin 绘图工作台**，在「设置」确认运行版本。默认安装目录为 `%LOCALAPPDATA%\Programs\OriginPlotStudio`，默认用户数据目录为 `%LOCALAPPDATA%\OriginPlotStudio`。便携版可检查和下载已配置的更新，首次运行安装包后即可在设置页完成后续升级。

建议使用独立 Windows 测试账户或虚拟机验收。旧版与新版安装包应由同一把受信公钥验证，并关联同一个测试发布仓库。

1. 安装较低版本，选择对应通道。导入一份测试数据，手动绘图并保存一个工程和 PNG，记下结果路径及文件摘要。另记录一个可辨认的设置项。
2. 在设置页检查较高版本，核对版本、发布时间、大小和更新日志。下载过程中查看已传字节与进度，取消一次，再重新下载。
3. 保存 Origin 中的工作，确认安装。验证工作台重新启动，设置页显示目标版本，同一文件可以再次打开、预览并进入 Origin 编辑。比较原结果的摘要，检查用户设置。再次检查更新，当前版本应无需重复安装。
4. 分别覆盖断网、下载中断、安装包内容变更、签名无效和安装失败。记录客户端提示、是否保留可运行版本、恢复网络后的重试结果。记录使用的标签、两个版本、Windows 和 Origin 版本，以及测试的具体结果。

### 核对七种发布模板

在装有已激活 Origin 的 Windows x64 电脑运行下列命令。脚本只使用随 EXE 发布的模板和合成数据，生成可编辑 Origin 工程、600 dpi 图片和核对报告。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\scripts\verify-release-templates.py .\build\release-template-qa
```

核对报告包含 Origin 版本、模板图页、轴单位、范围、图层和曲线点数。用同一发布 EXE 再走一遍导入和绘图，查看标题、图例和 EIS 放大窗。跨版本验收至少比对 Origin 2017C 与一台已安装 Origin 2021 或更新版本的 Windows 电脑。保留两份报告及参考图。

## 回退与修复发布

**安装中失败。** 重新打开工作台，在「设置」确认实际运行版本及本次安装结果。若无法启动，先保存已有数据目录，再从原仓库的历史 Release 下载并手动运行已验证的上一版安装包。

**新版已经成功安装，但绘图出现回归。** 先保存工程并退出工作台，保留用户数据和输出目录。确认旧版能读取当前配置，再手动运行历史签名版本的安装包。重新启动后在设置中核对版本，并重开一份原有工程。公共发布应在上一个可用版本的基础上提交修复，分配更高的补丁版本，重新运行验证和发布流程。客户端按版本顺序升级，已安装较高版本的用户可通过这个修复版本恢复。

**历史版本核对。** 用 `gh release list --repo $repo` 查看历史版本，`gh release view v1.0.0 --repo $repo` 查看指定版本的记录和资产。保留原标签、发布清单、签名及安装程序，以便复核和恢复。
