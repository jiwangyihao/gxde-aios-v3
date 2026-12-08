#pragma once

#include <QFont>
#include <QObject>
#include <QtQml/qqmlregistration.h>
#ifdef Q_OS_LINUX
#include <memory>
#endif

class SettingsFont : public QObject {
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON
    Q_PROPERTY(QFont value READ value NOTIFY valueChanged FINAL)
public:
    explicit SettingsFont(QObject *parent = nullptr);
    ~SettingsFont() override;
    QFont value() const { return m_font; }

signals:
    void valueChanged();

private:
    bool eventFilter(QObject *watched, QEvent *event) override;
    void setValue(const QFont &font);
    QFont m_font;
#ifdef Q_OS_LINUX
    struct GtkSizeWatch;
    std::unique_ptr<GtkSizeWatch> m_gtk;
#endif
};
