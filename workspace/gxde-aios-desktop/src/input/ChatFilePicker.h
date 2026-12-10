#pragma once

#include <QObject>
#include <QVariantList>
#include <QWindow>

// Window-modal native picker; opening/accepting it never invokes the engine.
class ChatFilePicker : public QObject {
    Q_OBJECT
public:
    using QObject::QObject;
    Q_INVOKABLE void open(QWindow *window, const QString &workspacePath, QObject *draft);
signals:
    void filesPicked(QObject *draft, const QVariantList &files);
    void canceled(QObject *draft);
private:
    bool m_open = false;
};
