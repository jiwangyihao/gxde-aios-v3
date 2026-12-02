#include "AboutInfo.h"
#include "engine/ChatEngine.h"
#include "extensions/ExtensionHost.h"
#include <QtGlobal>

AboutInfo::AboutInfo(ChatEngine *engine, ExtensionHost *extensions, QObject *parent)
    : QObject(parent), m_dshConnected(engine->connected()), m_bridgeVersion(extensions->bridgeVersion())
{
    // The installed DSH gateway's RemoteEventHostInfo and the frozen
    // protocol/samples.json ready frame contain host.home, not a release.
    // Do not substitute a package on disk or contract.json's build-time pin.
    connect(engine, &ChatEngine::changed, this, [this, engine] {
        const bool connected = engine->connected();
        if (m_dshConnected == connected) return;
        m_dshConnected = connected;
        emit runtimeChanged();
    });
    // ui/schema/contributions.schema.json defines top-level "bridge" as
    // the bridge release. ExtensionHost owns authentication and invalidation.
    connect(extensions, &ExtensionHost::changed, this, [this, extensions] {
        const QString version = extensions->bridgeVersion();
        if (m_bridgeVersion == version) return;
        m_bridgeVersion = version;
        emit runtimeChanged();
    });
}

QString AboutInfo::applicationRelease()
{
    return QStringLiteral(GXDE_DESKTOP_RELEASE);
}

QString AboutInfo::qtRuntimeVersion() const
{
    return QString::fromLatin1(qVersion());
}
