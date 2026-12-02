#pragma once

#include <QPointer>
#include <QRect>
#include <QTimer>
#include <QVariantMap>
#include <QWindow>

class QScreen;

class TodoWindowPlacement : public QObject {
    Q_OBJECT
public:
    explicit TodoWindowPlacement(QObject *parent = nullptr);
    Q_INVOKABLE void restore(QWindow *window, const QVariantMap &saved);
    Q_INVOKABLE void saveBeforeHide();

signals:
    void geometrySettled(const QRect &client);

protected:
    bool eventFilter(QObject *object, QEvent *event) override;

private:
    void watchScreen(QScreen *screen);
    void layoutChanged();
    void reconcile(bool save);

    QPointer<QWindow> m_window;
    QPointer<QScreen> m_screen;
    QTimer m_fit, m_save;
    QRect m_restore, m_requested;
};
