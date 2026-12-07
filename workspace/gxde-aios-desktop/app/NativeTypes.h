#pragma once
#include <QtQml/qqmlregistration.h>
#include "input/AttachmentDrop.h"
#include "input/LocalPreviewImage.h"
#include "input/ChatFilePicker.h"
#include "input/SelectedFilePolicy.h"
#include "chatview/ChatMarkdownDocument.h"
#include "chatview/MarkdownSections.h"
#include "desk/DeskDragSource.h"
#include "desk/LocalSpeech.h"
#include "desk/PortalPopupGate.h"
#include "desk/PortalPlacement.h"
#include "desk/TodoWindowPlacement.h"
#include "remote/RemoteQrCode.h"
#include "preferences/ChatWindowBackground.h"
#include "engine/DshManagement.h"
#if QT_VERSION < QT_VERSION_CHECK(6, 10, 0)
#include "engine/SessionFilterModel.h"
#endif

struct ManagementRegistration {
    Q_GADGET
    QML_FOREIGN(DshManagement)
    QML_NAMED_ELEMENT(DshManagement)
    QML_UNCREATABLE("Use the management controller for the active host")
};
struct WindowBackgroundRegistration {
    Q_GADGET
    QML_FOREIGN(ChatWindowBackground)
    QML_NAMED_ELEMENT(ChatWindowBackground)
};
struct MimeDropRegistration {
    Q_GADGET
    QML_FOREIGN(AttachmentDrop)
    QML_NAMED_ELEMENT(AttachmentDrop)
};
struct LocalPreviewRegistration {
    Q_GADGET
    QML_FOREIGN(LocalPreviewImage)
    QML_NAMED_ELEMENT(LocalPreviewImage)
};
struct ChatFilePickerRegistration {
    Q_GADGET
    QML_FOREIGN(ChatFilePicker)
    QML_NAMED_ELEMENT(ChatFilePicker)
};
struct SelectedFilePolicyRegistration {
    Q_GADGET
    QML_FOREIGN(SelectedFilePolicy)
    QML_NAMED_ELEMENT(SelectedFilePolicy)
    QML_SINGLETON
};
struct MarkdownRegistration {
    Q_GADGET
    QML_FOREIGN(ChatMarkdownDocument)
    QML_NAMED_ELEMENT(ChatMarkdownDocument)
};
struct MarkdownSectionsRegistration {
    Q_GADGET
    QML_FOREIGN(MarkdownSections)
    QML_NAMED_ELEMENT(MarkdownSections)
};
struct DragRegistration {
    Q_GADGET
    QML_FOREIGN(DeskDragSource)
    QML_NAMED_ELEMENT(DeskDragSource)
};
struct LocalSpeechRegistration {
    Q_GADGET
    QML_FOREIGN(LocalSpeech)
    QML_NAMED_ELEMENT(LocalSpeech)
};
struct PortalPopupGateRegistration {
    Q_GADGET
    QML_FOREIGN(PortalPopupGate)
    QML_NAMED_ELEMENT(PortalPopupGate)
};
struct PortalPlacementRegistration {
    Q_GADGET
    QML_FOREIGN(PortalPlacement)
    QML_NAMED_ELEMENT(PortalPlacement)
};
struct TodoWindowPlacementRegistration {
    Q_GADGET
    QML_FOREIGN(TodoWindowPlacement)
    QML_NAMED_ELEMENT(TodoWindowPlacement)
};
struct PairingQrRegistration {
    Q_GADGET
    QML_FOREIGN(RemoteQrCode)
    QML_NAMED_ELEMENT(RemoteQrCode)
};
#if QT_VERSION < QT_VERSION_CHECK(6, 10, 0)
struct SessionFilterRegistration {
    Q_GADGET
    QML_FOREIGN(SessionFilterModel)
    QML_NAMED_ELEMENT(SessionFilterModel)
};
#endif
