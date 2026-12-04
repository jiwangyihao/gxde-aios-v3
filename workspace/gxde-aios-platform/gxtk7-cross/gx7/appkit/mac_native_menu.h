#ifndef GX7_APPKIT_MAC_NATIVE_MENU_H
#define GX7_APPKIT_MAC_NATIVE_MENU_H

#include <QtCore/QPoint>
#include <bernese/export.h>

class QWindow;

// GUI thread only. globalPosition is in Qt global logical coordinates. The
// menu targets this existing window, without activating the application.
BERNESE_EXPORT bool gx7ShowMacSystemMenu(QWindow *window,
                                        const QPoint &globalPosition);

#endif
