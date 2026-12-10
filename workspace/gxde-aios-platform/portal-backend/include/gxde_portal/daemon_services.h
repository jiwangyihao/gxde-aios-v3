#pragma once

#include <QObject>
#include <QVariantMap>
#include <memory>

namespace gxde::platform {

// Session-bus name availability, not an engine health check. No business calls.
class DaemonServices final : public QObject {
    Q_OBJECT
public:
    explicit DaemonServices(QObject *parent = nullptr);
    ~DaemonServices() override;

    // ocr, tts, translate: owned / activatable / absent / unknown / unsupported.
    QVariantMap states() const { return m_states; }
public slots:
    void refresh();
signals:
    void changed();
private:
    QVariantMap m_states;
#ifdef Q_OS_LINUX
    struct Watch;
    std::unique_ptr<Watch> m_watch;
#endif
};

} // namespace gxde::platform
