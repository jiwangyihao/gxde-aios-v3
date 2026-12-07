#pragma once

#include <QObject>
#include <QStringList>
#include <QUrl>

class ChatWindowBackground : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool configured READ configured NOTIFY changed)
    Q_PROPERTY(bool enabled READ enabled NOTIFY changed)
    Q_PROPERTY(QStringList paths READ paths NOTIFY changed)
public:
    explicit ChatWindowBackground(QObject *parent = nullptr);
    bool configured() const { return state != Empty; }
    bool enabled() const { return state == Visible; }
    QStringList paths() const { return enabled() ? QStringList{prefix} : QStringList{}; }
    Q_INVOKABLE QString selectImage(const QUrl &url);
    Q_INVOKABLE QString setEnabled(bool wanted);
signals:
    void changed();
    void imageReplaced();
private:
    enum State { Empty, Hidden, Visible };
    State state = Empty;
    QString prefix, visibleFile, hiddenFile;
};
