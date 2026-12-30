<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="zh" sourcelanguage="en">
    <context>
        <name>RemoteController</name>
        <message>
            <source>Sign in to the local DSH instance to manage Remote.</source>
            <translation>登录本机的 DSH 实例后才能使用远程管理。</translation>
        </message>
        <message>
            <source>Host management is restricted to the authenticated DSH instance on this computer (loopback). A remote DSH connection cannot confirm a Host pairing here.</source>
            <translation>主机管理仅限于此计算机上已认证的 DSH 实例（回环地址）。远程 DSH 连接无法在此确认主机配对。</translation>
        </message>
        <message>
            <source>Remote control service unavailable; Host online state is unknown.</source>
            <translation>远程控制服务不可用；主机在线状态未知。</translation>
        </message>
        <message>
            <source>The Remote control route is available, but no Host runtime is available. Enable/configure ds-harness-remote in this DSH profile.</source>
            <translation>远程控制路由可用，但没有可用的主机运行时。请在此 DSH 配置中启用/配置 ds-harness-remote。</translation>
        </message>
        <message>
            <source>Host is not configured. Set the Remote service URL in the DSH plugin settings.</source>
            <translation>主机尚未配置。请在 DSH 插件设置中填写远程服务地址。</translation>
        </message>
        <message>
            <source>Host is reconnecting to the Remote service.</source>
            <translation>主机正在重新连接远程服务。</translation>
        </message>
        <message>
            <source>Host is online on the Remote service.</source>
            <translation>主机已在线连接远程服务。</translation>
        </message>
        <message>
            <source>Host is not authorized. Pair a phone or authorize it in the Remote plugin.</source>
            <translation>主机尚未授权。请配对手机，或在远程插件中完成授权。</translation>
        </message>
        <message>
            <source>Host is authorized but currently offline.</source>
            <translation>主机已获授权，但当前离线。</translation>
        </message>
        <message>
            <source>Creating the pairing may have succeeded. Refresh status before creating another code.</source>
            <translation>配对可能已创建成功。请先刷新状态，再创建新的代码。</translation>
        </message>
        <message>
            <source>No active pairing. A new code is created only when you request it.</source>
            <translation>当前没有活跃的配对。只有请求时才会创建新代码。</translation>
        </message>
        <message>
            <source>The local pairing deadline has elapsed. The QR and confirmation are disabled; refresh to obtain the service's final state.</source>
            <translation>本地配对期限已过。二维码和确认操作已禁用；请刷新以获取服务的最终状态。</translation>
        </message>
        <message>
            <source>Cancellation is not yet confirmed. The QR is hidden; check status or explicitly retry cancellation.</source>
            <translation>取消尚未确认。二维码已隐藏；请检查状态，或明确重试取消操作。</translation>
        </message>
        <message>
            <source>Scan with DSH Go, verify this Host fingerprint on the phone, then confirm on the phone.</source>
            <translation>请使用 DSH Go 扫描，在手机上核对该主机指纹，然后在手机上确认。</translation>
        </message>
        <message>
            <source>A verification submission is already recorded. Recover that exact submission; do not enter another code.</source>
            <translation>验证提交已记录。请恢复该次提交，不要输入其他代码。</translation>
        </message>
        <message>
            <source>The verification result is unknown. Refresh status; do not submit a different code.</source>
            <translation>验证结果未知。请刷新状态；不要提交其他代码。</translation>
        </message>
        <message>
            <source>The phone has claimed this code. Compare its identity below and enter the eight digits shown on that phone.</source>
            <translation>手机已认领此代码。请在下方比对其身份，并输入该手机显示的八位数字。</translation>
        </message>
        <message>
            <source>The verification code was accepted, but device binding is not complete. Recover the original submission to finish; access has not yet been granted.</source>
            <translation>验证码已接受，但设备绑定尚未完成。请恢复原始提交以完成绑定；访问权限尚未授予。</translation>
        </message>
        <message>
            <source>Device binding completed and the plugin saved the Host authorization. Tool approvals remain separate.</source>
            <translation>设备绑定已完成，插件已保存主机授权。工具批准仍然独立。</translation>
        </message>
        <message>
            <source>The service completed binding, but the plugin has not confirmed saving the Host authorization. Refresh status to check it.</source>
            <translation>服务已完成配对，但插件尚未确认已保存主机授权。请刷新状态核对。</translation>
        </message>
        <message>
            <source>Pairing failed. A new pairing requires a new scan and confirmation.</source>
            <translation>配对失败。新的配对需要重新扫描并确认。</translation>
        </message>
        <message>
            <source>Pairing was cancelled by the service. No new device authorization was completed.</source>
            <translation>服务已取消配对。未完成新的设备授权。</translation>
        </message>
        <message>
            <source>Pairing expired. Create a new code to start again.</source>
            <translation>配对已过期。请创建新代码以重新开始。</translation>
        </message>
        <message>
            <source>The plugin no longer reports this pairing session. Completion or revocation is unconfirmed. Check this Host’s trusted devices.</source>
            <translation>插件不再显示这次配对。尚不能确认配对已完成或授权已撤销，请核对当前主机的受信任设备。</translation>
        </message>
        <message>
            <source>This Host revoked access for the selected device. Refreshing trusted devices.</source>
            <translation>当前主机已撤销所选设备的访问权限。正在刷新受信任设备列表。</translation>
        </message>
        <message>
            <source>The action was not confirmed. Refresh status to check the result before retrying.</source>
            <translation>操作结果未确认。请先刷新状态，核对结果后再决定是否重试。</translation>
        </message>
        <message>
            <source>Remote sign-out completed. Refreshing Host status. DSH login and tool decisions were not changed.</source>
            <translation>远程登出已完成。正在刷新主机状态。DSH 登录和工具决定未受影响。</translation>
        </message>
        <message>
            <source>The plugin accepted the Host reconnect request. Waiting for its reported online state.</source>
            <translation>插件已接受主机重连请求。正在等待其报告在线状态。</translation>
        </message>
        <message>
            <source>The Host or pairing changed while this action was being reviewed. Check the current identities and confirm again. No action was sent.</source>
            <translation>审核此操作期间主机或配对发生了变化。请检查当前身份并重新确认。未发送任何操作。</translation>
        </message>
        <message>
            <source>Enter exactly eight ASCII digits from the phone, including leading zeros. No submission was sent.</source>
            <translation>请输入手机上的八位 ASCII 数字（包括前导零）。未发送提交。</translation>
        </message>
    </context>
    <context>
        <name>QObject</name>
        <message>
            <source>This device is no longer trusted by this Host. Refresh the device list.</source>
            <translation>此设备已不在当前主机的信任列表中。请刷新设备列表。</translation>
        </message>
        <message>
            <source>The device identity has changed. Check the new fingerprint before confirming again.</source>
            <translation>设备身份已变化。请核对新指纹后重新确认。</translation>
        </message>
        <message>
            <source>This Host or Remote service does not expose this operation. Update/configure the Remote plugin; no alternative authorization was attempted.</source>
            <translation>此主机或远程服务未提供此操作。请更新/配置远程插件；未尝试其他授权方式。</translation>
        </message>
        <message>
            <source>Configure the Remote service URL in the DSH Remote plugin before pairing.</source>
            <translation>请先在 DSH 远程插件中配置远程服务地址，再进行配对。</translation>
        </message>
        <message>
            <source>The single verification attempt is already used. Refresh status and recover the original submission; do not enter another code.</source>
            <translation>单次验证尝试已使用。请刷新状态并恢复原始提交；不要输入其他代码。</translation>
        </message>
        <message>
            <source>This pairing is not ready or is no longer available. Refresh its status before starting a new pairing.</source>
            <translation>此配对尚未准备好，或已不再可用。请刷新其状态后再开始新的配对。</translation>
        </message>
        <message>
            <source>The service is rate-limiting requests. Wait, then refresh status before retrying.</source>
            <translation>请求过于频繁。请稍候，刷新状态后再决定是否重试。</translation>
        </message>
        <message>
            <source>The device/account identity conflicts with this pairing. No identities were merged or transferred.</source>
            <translation>设备/账户身份与此配对冲突。未合并或转移任何身份。</translation>
        </message>
        <message>
            <source>Remote device authorization is missing, expired, or revoked. Authorize this Host again explicitly.</source>
            <translation>远程设备授权缺失、已过期或已撤销。请明确地重新授权此主机。</translation>
        </message>
        <message>
            <source>This device identity is not authorized for that operation. Device pairing does not grant account-wide permissions.</source>
            <translation>此设备身份未获准执行该操作。设备配对不会授予账户范围的权限。</translation>
        </message>
        <message>
            <source>The Remote plugin returned an invalid or mismatched response. The result is unconfirmed; refresh status before retrying.</source>
            <translation>远程插件返回的响应无效或与请求不符，结果未确认。请刷新状态，核对后再决定是否重试。</translation>
        </message>
        <message>
            <source>The authenticated local Remote control service is unavailable. Ensure ds-harness-remote is enabled in this DSH instance.</source>
            <translation>经认证的本地远程控制服务不可用。请确认此 DSH 实例已启用 ds-harness-remote。</translation>
        </message>
        <message>
            <source>The pairing result is not yet known. Refresh status or recover the original submission; never guess another code.</source>
            <translation>配对结果尚未知晓。请刷新状态或恢复原始提交；切勿猜测其他代码。</translation>
        </message>
        <message>
            <source>The Remote operation failed. Refresh status before retrying; a submitted change may already have taken effect.</source>
            <translation>远程操作失败。请刷新状态后再重试；已提交的更改可能已经生效。</translation>
        </message>
    </context>
    <context>
        <name>ChatEngine</name>
        <message>
            <source>Host heartbeat timed out; reconnecting.</source>
            <translation>主机连接超时，正在重新连接。</translation>
        </message>
        <message>
            <source>Message version receipts could not be accessed: %1.</source>
            <translation>无法读取消息版本记录：%1。</translation>
        </message>
        <message>
            <source>The host did not return the exact committed user message.</source>
            <translation>主机返回的结果没有与已提交内容完全匹配的用户消息。</translation>
        </message>
        <message>
            <source>The connection changed or ended; the ordering result is unconfirmed. Refresh the session list to check.</source>
            <translation>连接已更换或断开，排序结果未确认。请刷新会话列表核对。</translation>
        </message>
    </context>
    <context>
        <name>ExtensionHost</name>
        <message>
            <source>Choose an absolute local pack directory.</source>
            <translation>请选择本机形象包目录的绝对路径。</translation>
        </message>
        <message>
            <source>Connect to DSH to discover native extensions.</source>
            <translation>请先连接 DSH，再刷新原生扩展列表。</translation>
        </message>
        <message>
            <source>Connect to DSH to open an extension panel.</source>
            <translation>请先连接 DSH，再打开扩展面板。</translation>
        </message>
        <message>
            <source>Enable Web extensions and enter an HTTPS URL in extension settings first.</source>
            <translation>请先在扩展设置中启用网页扩展，并输入 HTTPS 网址。</translation>
        </message>
        <message>
            <source>Enable a compatible, ready extension before using its contributions.</source>
            <translation>请先启用兼容且已就绪的扩展，再使用其功能。</translation>
        </message>
        <message>
            <source>Extension action arguments exceed 1 KiB.</source>
            <translation>扩展操作的参数超过 1 KiB。</translation>
        </message>
        <message>
            <source>Extension actions require an authenticated DSH connection.</source>
            <translation>扩展操作需要已登录的 DSH 连接。</translation>
        </message>
        <message>
            <source>Extension data stopped: %1</source>
            <translation>扩展数据已停止更新：%1</translation>
        </message>
        <message>
            <source>Extension discovery failed: %1</source>
            <translation>未能读取扩展列表：%1</translation>
        </message>
        <message>
            <source>Extension image cache limit reached.</source>
            <translation>扩展图片缓存已达上限。</translation>
        </message>
        <message>
            <source>Extension image rejected: %1</source>
            <translation>扩展图片已被拒绝：%1</translation>
        </message>
        <message>
            <source>Extension live connection: %1</source>
            <translation>扩展实时连接：%1</translation>
        </message>
        <message>
            <source>Extension live data exceeds 32 KiB.</source>
            <translation>扩展实时数据超过 32 KiB。</translation>
        </message>
        <message>
            <source>Extension panel failed: %1</source>
            <translation>扩展面板加载失败：%1</translation>
        </message>
        <message>
            <source>Extension stream: %1</source>
            <translation>扩展数据流：%1</translation>
        </message>
        <message>
            <source>Extension: %1</source>
            <translation>扩展：%1</translation>
        </message>
        <message>
            <source>Image cache exceeds 8 MiB</source>
            <translation>图片缓存超过 8 MiB</translation>
        </message>
        <message>
            <source>Insert requires a selected conversation.</source>
            <translation>请先选中会话，再插入内容。</translation>
        </message>
        <message>
            <source>Invalid extension contributions response (expected protocol v1 and at most 128 plugins).</source>
            <translation>扩展列表响应无效：需要协议 v1，且最多支持 128 个插件。</translation>
        </message>
        <message>
            <source>Invalid extension panel response. Please reload the panel.</source>
            <translation>扩展面板响应无效。请重新加载面板。</translation>
        </message>
        <message>
            <source>Invalid or duplicate extension package identifier.</source>
            <translation>扩展包标识无效或重复。</translation>
        </message>
        <message>
            <source>Malformed extension stream frame.</source>
            <translation>扩展数据帧格式无效。</translation>
        </message>
        <message>
            <source>Oversized extension stream frame rejected.</source>
            <translation>扩展数据帧过大，已拒绝接收。</translation>
        </message>
        <message>
            <source>Panel data exceeds 32 KiB.</source>
            <translation>面板数据超过 32 KiB。</translation>
        </message>
        <message>
            <source>Patched panel data exceeds 32 KiB.</source>
            <translation>更新后的面板数据超过 32 KiB。</translation>
        </message>
        <message>
            <source>Requires capabilities unavailable in this native host</source>
            <translation>此原生宿主不具备所需能力</translation>
        </message>
        <message>
            <source>Select a conversation before opening this session panel.</source>
            <translation>请先选中会话，再打开此会话面板。</translation>
        </message>
        <message>
            <source>Select a conversation/message first</source>
            <translation>请先选中会话或消息</translation>
        </message>
        <message>
            <source>The action is not declared in the displayed panel.</source>
            <translation>当前面板未声明此操作。</translation>
        </message>
        <message>
            <source>The panel is no longer enabled.</source>
            <translation>此面板已停用。</translation>
        </message>
        <message>
            <source>The requested panel does not belong to an enabled extension.</source>
            <translation>请求的面板不属于已启用的扩展。</translation>
        </message>
        <message>
            <source>The saved Web extension URL is invalid.</source>
            <translation>已保存的网页扩展网址无效。</translation>
        </message>
        <message>
            <source>The selected mascot pack is unavailable. Choose another pack or Off.</source>
            <translation>所选形象包不可用。请选择其他包或「不使用形象包」。</translation>
        </message>
        <message>
            <source>This extension action needs a selected conversation or message.</source>
            <translation>此扩展操作需要先选中会话或消息。</translation>
        </message>
        <message>
            <source>This extension already has four actions in progress.</source>
            <translation>此扩展已有四项操作正在进行。</translation>
        </message>
        <message>
            <source>This extension has no compatible native contribution.</source>
            <translation>此扩展没有兼容的原生功能。</translation>
        </message>
        <message>
            <source>Turn notes are read-only and cannot be invoked.</source>
            <translation>回合说明为只读内容，不能作为操作执行。</translation>
        </message>
        <message>
            <source>Unsupported extension stream version.</source>
            <translation>不支持此扩展数据流版本。</translation>
        </message>
        <message>
            <source>Unsupported native slash command: %1</source>
            <translation>不支持的原生斜杠命令：%1</translation>
        </message>
        <message>
            <source>Web extension URL must be a credential-free HTTPS address.</source>
            <translation>网页扩展地址必须是不含凭据的 HTTPS 网址。</translation>
        </message>
        <message>
            <source>The extension connection closed; outstanding results are unknown. Reconnect and check the affected conversation or extension before retrying.</source>
            <translation>扩展连接已断开，尚未收到结果的操作状态未知。请重新连接，在相关会话或扩展中核对后再决定是否重试。</translation>
        </message>
        <message>
            <source>An extension action timed out. Its result is unknown; check the affected conversation or extension before retrying.</source>
            <translation>扩展操作超时，结果未知。请先在相关会话或扩展中核对，再决定是否重试。</translation>
        </message>
        <message>
            <source>Extension action was not confirmed: %1. Check the affected conversation or extension before retrying.</source>
            <translation>扩展操作结果未确认：%1。请先在相关会话或扩展中核对，再决定是否重试。</translation>
        </message>
        <message>
            <source>Extension response arrived too late; its result is unconfirmed. Check the affected conversation or extension before retrying.</source>
            <translation>收到扩展回复时已超时，操作结果未确认。请先在相关会话或扩展中核对，再决定是否重试。</translation>
        </message>
        <message>
            <source>The extension returned an invalid action response; its result is unconfirmed. Check the affected conversation or extension before retrying.</source>
            <translation>扩展返回的操作响应无效，结果未确认。请先在相关会话或扩展中核对，再决定是否重试。</translation>
        </message>
        <message>
            <source>The extension returned invalid deferred-action details; its result is unconfirmed. Check the affected conversation or extension before retrying.</source>
            <translation>扩展返回的后续操作信息无效，结果未确认。请先在相关会话或扩展中核对，再决定是否重试。</translation>
        </message>
        <message>
            <source>Extension action completion is unconfirmed: %1. Check the affected conversation or extension before retrying.</source>
            <translation>尚未确认扩展操作是否完成：%1。请先在相关会话或扩展中核对，再决定是否重试。</translation>
        </message>
        <message>
            <source>Extension action refused: %1</source>
            <translation>扩展操作被拒绝：%1</translation>
        </message>
    </context>
    <context>
        <name>MascotPacks</name>
        <message>
            <source>PNG is missing, unreadable, or exceeds 1 MiB</source>
            <translation>PNG 缺失、不可读或超过 1 MiB</translation>
        </message>
        <message>
            <source>Artwork must be a PNG file</source>
            <translation>绘图必须是 PNG 文件</translation>
        </message>
        <message>
            <source>Truncated PNG chunk</source>
            <translation>PNG 数据块不完整</translation>
        </message>
        <message>
            <source>Animated PNG artwork is not permitted</source>
            <translation>不支持动画 PNG 绘图</translation>
        </message>
        <message>
            <source>PNG checksum is invalid</source>
            <translation>PNG 校验和无效</translation>
        </message>
        <message>
            <source>PNG is incomplete or has trailing data</source>
            <translation>PNG 不完整或包含多余数据</translation>
        </message>
        <message>
            <source>PNG exceeds the 4096-side or 16 MiB decoded-image budget</source>
            <translation>PNG 边长超过 4096 像素或解码后超过 16 MiB</translation>
        </message>
        <message>
            <source>PNG decoder rejected the artwork</source>
            <translation>无法解码 PNG 绘图</translation>
        </message>
        <message>
            <source>Pack discovery limit reached</source>
            <translation>已达到形象包扫描上限</translation>
        </message>
        <message>
            <source>%1: pack directory escapes the selected root</source>
            <translation>%1：形象包目录位于所选根目录之外</translation>
        </message>
        <message>
            <source>%1: missing or escaping mascot.json</source>
            <translation>%1：找不到 mascot.json，或路径超出形象包目录</translation>
        </message>
        <message>
            <source>%1: manifest is unreadable or exceeds 16 KiB</source>
            <translation>%1：清单不可读或超过 16 KiB</translation>
        </message>
        <message>
            <source>expected a frozen version 2 JSON object</source>
            <translation>清单必须是符合第 2 版格式的 JSON 对象</translation>
        </message>
        <message>
            <source>invalid name or invalid/duplicate pack id</source>
            <translation>名称无效，或形象包 ID 无效或重复</translation>
        </message>
        <message>
            <source>unknown manifest fields are not allowed</source>
            <translation>清单含有不支持的字段</translation>
        </message>
        <message>
            <source>unknown theme fields are not allowed</source>
            <translation>清单含有不支持的主题字段</translation>
        </message>
        <message>
            <source>%1 artwork has unknown fields</source>
            <translation>%1 绘图包含不支持的字段</translation>
        </message>
        <message>
            <source>%1 artwork is missing valid %2 metadata</source>
            <translation>%1 绘图缺少有效的 %2 元数据</translation>
        </message>
        <message>
            <source>%1 source must be a credential-free HTTPS URL</source>
            <translation>%1 的 source 必须是不含凭据的 HTTPS 网址</translation>
        </message>
        <message>
            <source>%1 needs a licenseUrl or licenseFile</source>
            <translation>%1 需要提供 licenseUrl 或 licenseFile</translation>
        </message>
        <message>
            <source>%1 licenseUrl must be a credential-free HTTPS URL</source>
            <translation>%1 的 licenseUrl 必须是不含凭据的 HTTPS 网址</translation>
        </message>
        <message>
            <source>%1 licenseFile is not a contained readable file of at most 16 KiB</source>
            <translation>%1 的 licenseFile 必须是包内可读且不超过 16 KiB 的文件</translation>
        </message>
        <message>
            <source>%1 licenseFile must be bounded UTF-8 text</source>
            <translation>%1 的 licenseFile 必须是不超过大小上限的 UTF-8 文本</translation>
        </message>
        <message>
            <source>A shared artwork file must have identical attribution in both themes</source>
            <translation>两种主题共用同一绘图时，署名信息必须一致</translation>
        </message>
        <message>
            <source>The pack directory is no longer contained in the selected root</source>
            <translation>形象包目录已不在所选根目录内</translation>
        </message>
        <message>
            <source>The active artwork's license file is unavailable</source>
            <translation>当前绘图的许可文件不可用</translation>
        </message>
        <message>
            <source>%1 · %2
%3
License: %4
Source: %5
Changes: %6</source>
            <translation>%1 · %2
%3
许可：%4
来源：%5
修改：%6</translation>
        </message>
        <message>
            <source>Artwork: %1</source>
            <translation>绘图：%1</translation>
        </message>
        <message>
            <source>License file: %1</source>
            <translation>许可文件：%1</translation>
        </message>
    </context>
    <context>
        <name>KitDocument</name>
        <message>
            <source>Effect count exceeds four; additional effects were discarded</source>
            <translation>效果超过四项，多余部分已丢弃</translation>
        </message>
        <message>
            <source>Effect is not allowed after a deferred action</source>
            <translation>延迟操作完成后不允许此效果</translation>
        </message>
        <message>
            <source>Static action cannot patch or refresh</source>
            <translation>静态操作不能更新或刷新面板</translation>
        </message>
        <message>
            <source>Effect text has an invalid length</source>
            <translation>效果文本长度无效</translation>
        </message>
        <message>
            <source>Invalid command data</source>
            <translation>命令数据无效</translation>
        </message>
        <message>
            <source>Page is not supported by this native host</source>
            <translation>此原生宿主不支持该页面</translation>
        </message>
        <message>
            <source>Only credential-free HTTPS links are allowed</source>
            <translation>只允许不含凭据的 HTTPS 链接</translation>
        </message>
        <message>
            <source>Invalid target contribution</source>
            <translation>目标扩展项无效</translation>
        </message>
        <message>
            <source>Patch must be an object of at most 16 KiB</source>
            <translation>更新数据必须是不超过 16 KiB 的对象</translation>
        </message>
        <message>
            <source>Unsupported effect: %1</source>
            <translation>不支持的效果：%1</translation>
        </message>
        <message>
            <source>Image exceeds the 1 MiB limit or is empty</source>
            <translation>图片为空或超过 1 MiB</translation>
        </message>
        <message>
            <source>Only PNG, JPEG, WebP and GIF raster images are supported</source>
            <translation>只支持 PNG、JPEG、WebP 和 GIF 位图</translation>
        </message>
        <message>
            <source>Image pixel budget exceeded</source>
            <translation>图片像素数超过上限</translation>
        </message>
        <message>
            <source>Image decoder rejected the file</source>
            <translation>此文件无法解码为图片</translation>
        </message>
        <message>
            <source>Inline image exceeds 64 KiB</source>
            <translation>内嵌图片超过 64 KiB</translation>
        </message>
        <message>
            <source>Not an allowed inline raster image</source>
            <translation>不是允许的内嵌位图</translation>
        </message>
        <message>
            <source>Invalid base64 image</source>
            <translation>图片的 Base64 编码无效</translation>
        </message>
    </context>
    <context>
        <name>KitSettings/gxde-plugin-workspace</name>
        <message>
            <source>Workspace</source>
            <translation>工作区</translation>
        </message>
    </context>
    <context>
        <name>KitSettings/gxde-plugin-desktop-control</name>
        <message>
            <source>Desktop safety</source>
            <translation>桌面安全</translation>
        </message>
    </context>
    <context>
        <name>QPlatformTheme</name>
        <message>
            <source>Close</source>
            <translation>关闭</translation>
        </message>
    </context>
    <context>
        <name>ModelAccountSettingsPage</name>
        <message><source>China (Beijing)</source><translation>中国（北京）</translation></message>
        <message><source>Singapore (International)</source><translation>新加坡（国际）</translation></message>
        <message><source>Singapore</source><translation>新加坡</translation></message>
        <message><source>US (Virginia)</source><translation>美国（弗吉尼亚）</translation></message>
        <message><source>China (Hong Kong)</source><translation>中国（香港）</translation></message>
    </context>
</TS>
