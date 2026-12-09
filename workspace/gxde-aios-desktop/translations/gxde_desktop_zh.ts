<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="zh" sourcelanguage="en">
    <context>
        <name>RemoteController</name>
        <message>
            <source>Host is not configured. Set the Remote service URL in the DSH plugin settings.</source>
            <translation>主机尚未配置。请在 DSH 插件设置中填写远程服务地址。</translation>
        </message>
        <message>
            <source>The service completed binding, but the plugin has not confirmed saving the Host authorization. Refresh status to check it.</source>
            <translation>服务已完成配对，但插件尚未确认已保存主机授权。请刷新状态核对。</translation>
        </message>
        <message>
            <source>The plugin no longer reports this pairing session. Completion or revocation is unconfirmed. Check this device's authorization in the Remote service's device management.</source>
            <translation>插件不再显示这次配对。尚不能确认配对已完成或授权已撤销，请到远程服务的设备管理中核对此设备的授权。</translation>
        </message>
        <message>
            <source>The action was not confirmed. Refresh status to check the result before retrying.</source>
            <translation>操作结果未确认。请先刷新状态，核对结果后再决定是否重试。</translation>
        </message>
    </context>
    <context>
        <name>QObject</name>
        <message>
            <source>The service is rate-limiting requests. Wait, then refresh status before retrying.</source>
            <translation>请求过于频繁。请稍候，刷新状态后再决定是否重试。</translation>
        </message>
        <message>
            <source>The Remote plugin returned an invalid or mismatched response. The result is unconfirmed; refresh status before retrying.</source>
            <translation>远程插件返回的响应无效或与请求不符，结果未确认。请刷新状态，核对后再决定是否重试。</translation>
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
</TS>
