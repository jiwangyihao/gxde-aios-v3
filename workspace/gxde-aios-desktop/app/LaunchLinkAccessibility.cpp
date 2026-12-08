#include "LaunchLinkAccessibility.h"
#include <QtQuick/private/qaccessiblequickitem_p.h>

#if QT_CONFIG(accessibility)
namespace {
// Text, selection, state (including passwordEdit), and focus continue to use
// the same Qt Quick item. Only its application-authored purpose is public.
class LaunchLinkAccessible final : public QAccessibleQuickItem {
public:
    using QAccessibleQuickItem::QAccessibleQuickItem;

    QString text(QAccessible::Text kind) const override {
        if (kind == QAccessible::Name)
            return object()->property("launchLinkPurpose").toString();
        return QAccessibleQuickItem::text(kind);
    }
};

QAccessibleInterface *launchLinkFactory(const QString &key, QObject *object) {
    if (key != QLatin1String("QQuickTextField") || object->metaObject()->indexOfProperty("launchLinkPurpose") < 0)
        return nullptr;
    return new LaunchLinkAccessible(static_cast<QQuickItem *>(object));
}
} // namespace
#endif

void installLaunchLinkAccessibility() {
#if QT_CONFIG(accessibility)
    QAccessible::installFactory(launchLinkFactory);
#endif
}
