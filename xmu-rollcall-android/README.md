# 课点签到 · Android 客户端（实验性）

[alkali210/XMU-Rollcall-Bot](https://github.com/alkali210/XMU-Rollcall-Bot) 的安卓移植，参考提交 `97e708b7b649d287587ab4e3ef882fc0853a3a24`。项目使用 Java、安卓原生界面和 OkHttp。APK 内含运行所需的类库，手机无需安装 Python、Termux 或自行部署服务器。适用于 Android 8.0 及以上，建议使用已更新的系统 WebView。

## 验证范围

已在 Android 11 和 15 模拟器上检查安装、启动及离线用例。Android 15 的模拟器曾发生 WebView 渲染进程退出，已加入恢复提示。真实校园登录、推送和课堂提交仍待实测。

## 第一次使用

1. 打开「课点签到」，点「登录厦大账号」，在厦门大学网页内完成身份认证。若默认入口无法完成跳转，点「换个入口」，登录教学平台后点「验证登录」。
2. 在首页核对「数字签到」和「雷达签到」。数字签到默认收到推送后自动提交，可改为仅提醒。雷达默认仅提醒，需手动选择「手机定位」或「已存位置」才能自动提交。仅在本人实际到课且符合课堂规定时使用。
3. 「设置」中可调整常规查询间隔、网络重试、定时停止和等待条件。默认间隔 60 秒。等待比例默认 10%，按学生总数向上取整。填 0 可以直接提交，填正整数则等待相应人数。等待时可跳过，每轮最长 5 分钟。若平台未返回人数，请手动跳过或将等待设为 0。
4. 在老师发起签到前点「开始监控」，核对账号与配置，允许通知。系统通知栏可以停止。数字推送须在监控开启时接收，错过了可以在任务卡片手动输入四位数字。二维码请在校方应用内扫码。
5. 「已提交」表示提交接口已返回，最终结果请在教学平台核对。若网络中断导致结果不明，应用会提示核对。监控结束后可从「记录」查看最近 120 条事件。

## 范围和限制

- 本机可留存多个账号的教学平台会话，每次监控一个。切换、删除和修改配置前先停止监控。登录过期需回到官方网页重新认证。
- 账号认证沿用上游依赖 xmulogin 使用的校方 OpenID Connect 流程，加入 state 校验与 PKCE。教学平台入口可作备用。密码由校方网页处理。应用只向教学平台的 HTTPS 和 WSS 接口发送其登录会话。
- 应用通过 Android Keystore 和 AES-GCM 保存会话、位置、配置和本机记录。移除账号同时清除其记录。各账号共用的已存位置请另行删除。等待时只在内存中统计人数，不保存名单或数字码。
- 雷达定位只在主动获取位置或已启用手机自动定位且有待提交的雷达任务时请求。手动输入按纬度、经度的顺序。已存位置只在启用相应模式后按列表提交，收到明确的位置拒绝响应才继续检查下一处。
- 系统可能因省电、后台时长限制、系统 WebView 异常或网络变化而影响监控。若网页组件中断，可点「刷新」或更新 Android 系统 WebView。应用不在开机后自行启动。
- 离线用例覆盖了请求格式、认证会话轮换、数字推送匹配、活动状态、等待策略、位置、网络异常及重复提交保护。未使用真实厦大账号和正在进行的课堂签到测试。校方接口和认证策略变化会影响可用性。

## 构建

Android Studio 可直接打开本目录 `xmu-rollcall-android/`。以下命令均在本目录运行。工程配置使用 Android Gradle Plugin 8.7.3、JDK 17、Gradle 8.9 和 Android SDK 35。可使用 Android Studio 的调试构建，或用已安装的 Gradle 运行 `gradle :app:assembleDebug`。

也可以用独立脚本构建。Linux 需要 JDK 17 或 21、Bash、curl、sha256sum、zip、unzip、openssl、Android SDK Platform 35 及 Build Tools 35.0.0。把 ANDROID_HOME 设置为本机 SDK 目录后，运行以下命令。

```bash
bash build.sh check
bash build.sh
```

脚本固定依赖版本，验证 SHA-256 摘要，执行离线用例，完成 DEX 编译、资源打包、对齐、签名和验签。输出为 `out/Kedian.apk`。首个本机构建会生成自己的签名文件，后续构建请保管好 `out/local.p12` 和 `out/.password`。也可用环境变量 SIGN_FILE、SIGN_ALIAS、SIGN_PASSWORD 指定已有密钥。本地签名只用于自己的安装包。更新时请使用与原安装包相同的签名密钥。

## 模拟器检查

仅在空白测试模拟器上运行。测试使用虚构会话，不会向学校提交数据。先执行主构建脚本，再运行以下命令。

```bash
bash tests/device.sh
adb install -r out/Kedian.apk
adb install -r out/test.apk
adb shell am instrument -w app.kedian.mobile.probes/app.kedian.mobile.DeviceChecks
```

测试运行器单独构建，不进入主 APK。应用源文件在 `app/src/main/java/app/kedian/mobile`。规则与状态管理分别位于 Rules、Engine，网络请求与实时推送分别位于 Api、Push，身份认证与本地加密分别位于 LoginActivity、Store。上游及第三方许可随 APK 保存在 `app/src/main/assets`，也可从「设置 → 开源许可」查看。
