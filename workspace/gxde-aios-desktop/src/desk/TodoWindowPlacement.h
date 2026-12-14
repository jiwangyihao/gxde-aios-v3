#pragma once

#include <QPointer>
#include <QRect>
#include <QTimer>
#include <QVariantMap>
#include <QWindow>
#include <memory>
#include <optional>

class QScreen;
namespace gxde::platform { class WindowEffects; }

class TodoWindowPlacement : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool backdropActive READ backdropActive NOTIFY backdropActiveChanged FINAL)
public:
    explicit TodoWindowPlacement(QObject *parent = nullptr);
    ~TodoWindowPlacement() override;
    bool backdropActive() const { return m_backdropActive; }
    Q_INVOKABLE bool startMove();
    Q_INVOKABLE void restore(QWindow *window, const QVariantMap &saved);
    Q_INVOKABLE void saveBeforeHide();
    Q_INVOKABLE void watchEditor(QWindow *window);
    Q_INVOKABLE void guardOpeningKey(int key);

signals:
    void geometrySettled(const QRect &client);
    void backdropActiveChanged();

protected:
    bool eventFilter(QObject *object, QEvent *event) override;

private:
    void applyRestore();
    void watchScreen(QScreen *screen);
    void layoutChanged();
    void reconcile(bool save);
    void fitEditor();
    void updateBackdrop();
    void clearBackdrop();
    void setBackdropActive(bool active);

    QPointer<QWindow> m_window;
    QPointer<QWindow> m_editor;
    QPointer<QScreen> m_screen;
    QTimer m_fit, m_save;
    int m_openingKey = 0;
    std::optional<quint64> m_openingRelease;
    QRect m_restore, m_requested;
    std::optional<QPoint> m_lastPosition;
    std::unique_ptr<gxde::platform::WindowEffects> m_effects;
    QTimer m_compositionCheck;
    bool m_backdropActive = false;
    bool m_blurApplied = false;
};
