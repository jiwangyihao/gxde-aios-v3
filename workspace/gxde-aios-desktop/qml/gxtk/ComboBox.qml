import QtQuick
import QtQuick.Templates as T

T.ComboBox {
    id: control

    implicitWidth: Math.max(implicitBackgroundWidth + leftInset + rightInset,
                            implicitContentWidth + leftPadding + rightPadding)
    implicitHeight: Math.max(implicitBackgroundHeight + topInset + bottomInset,
                             implicitContentHeight + topPadding + bottomPadding,
                             implicitIndicatorHeight + topPadding + bottomPadding)

    padding: Theme.spaceS
    spacing: Theme.spaceM
    leftPadding: padding + Theme.spaceS
                 + (mirrored && indicator && indicator.visible ? indicator.width + spacing : 0)
    rightPadding: padding + Theme.spaceS
                  + (!mirrored && indicator && indicator.visible ? indicator.width + spacing : 0)
    font.pixelSize: Theme.bodySize
    hoverEnabled: true

    indicator: Icon {
        implicitWidth: Theme.spaceXL
        implicitHeight: Theme.spaceXL
        x: control.mirrored ? control.padding + Theme.spaceS
                            : control.width - width - control.padding - Theme.spaceS
        y: control.topPadding + (control.availableHeight - height) / 2
        glyph: "chevronDown"
        color: control.enabled ? Theme.ink(control.palette) : Theme.muted(control.palette)
        Accessible.ignored: true
    }

    contentItem: T.TextField {
        padding: 0
        text: control.editable ? control.editText : control.displayText
        font: control.font
        enabled: control.editable
        autoScroll: control.editable
        readOnly: control.down
        inputMethodHints: control.inputMethodHints
        validator: control.validator
        selectByMouse: control.selectTextByMouse
        color: control.enabled ? Theme.ink(control.palette) : Theme.muted(control.palette)
        selectionColor: Theme.accent(control.palette)
        selectedTextColor: Theme.onAccent(control.palette)
        verticalAlignment: TextInput.AlignVCenter
        clip: true
        background: null
    }

    delegate: T.ItemDelegate {
        id: option

        width: ListView.view.width
        implicitWidth: implicitContentWidth + leftPadding + rightPadding
        implicitHeight: Math.max(Theme.controlHeight, implicitContentHeight + topPadding + bottomPadding)
        padding: Theme.spaceS
        leftPadding: Theme.spaceM
        rightPadding: Theme.spaceM
        spacing: Theme.spaceM
        palette: control.palette
        font: control.font
        text: control.textRole
              ? (Array.isArray(control.model) ? modelData[control.textRole] : model[control.textRole])
              : modelData
        highlighted: control.highlightedIndex === index
        hoverEnabled: control.hoverEnabled

        indicator: Icon {
            implicitWidth: Theme.spaceXL
            implicitHeight: Theme.spaceXL
            x: option.mirrored ? option.width - width - option.rightPadding : option.leftPadding
            y: option.topPadding + (option.availableHeight - height) / 2
            glyph: "check"
            color: Theme.accent(option.palette)
            visible: control.currentIndex === index
            Accessible.ignored: true
        }

        contentItem: Text {
            leftPadding: !option.mirrored ? option.indicator.width + option.spacing : 0
            rightPadding: option.mirrored ? option.indicator.width + option.spacing : 0
            text: option.text
            textFormat: Text.PlainText
            font: option.font
            color: option.enabled ? Theme.ink(option.palette) : Theme.muted(option.palette)
            horizontalAlignment: option.mirrored ? Text.AlignRight : Text.AlignLeft
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            LayoutMirroring.enabled: false
            Accessible.ignored: true
        }

        background: Rectangle {
            radius: Theme.radiusS
            color: option.down ? Theme.pressed(option.palette)
                   : option.highlighted ? Theme.selected(option.palette)
                   : option.hovered ? Theme.hover(option.palette) : "transparent"
            border.width: option.visualFocus ? 2 : 0
            border.color: Theme.outline(option.palette, option.visualFocus)
        }
    }

    background: Rectangle {
        implicitWidth: 160
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusM
        color: control.editable
               ? (control.enabled ? Theme.raised(control.palette) : Theme.subtle(control.palette))
               : Theme.face(control.palette, control.hovered, control.down, control.enabled)
        border.width: control.visualFocus
                      || (control.editable && control.contentItem && control.contentItem.activeFocus) ? 2 : 1
        border.color: Theme.outline(control.palette, control.visualFocus
                                   || (control.editable && control.contentItem && control.contentItem.activeFocus))
        visible: !control.flat || control.down || control.hovered || control.visualFocus
                 || (control.editable && control.contentItem && control.contentItem.activeFocus)
    }

    popup: T.Popup {
        y: control.height + Theme.spaceXS
        width: control.width
        implicitHeight: contentItem.implicitHeight + topPadding + bottomPadding
        height: Math.min(implicitHeight, control.Window.height - topMargin - bottomMargin)
        margins: Theme.spaceM
        padding: Theme.spaceXS
        palette: control.palette
        font: control.font

        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: control.delegateModel
            currentIndex: control.highlightedIndex
            highlightMoveDuration: 0
            boundsBehavior: Flickable.StopAtBounds
            LayoutMirroring.enabled: control.mirrored
            LayoutMirroring.childrenInherit: true

            T.ScrollBar.vertical: T.ScrollBar {
                id: scrollBar

                implicitWidth: Theme.spaceM
                implicitHeight: Theme.controlHeight
                padding: 1
                policy: T.ScrollBar.AsNeeded
                hoverEnabled: true
                minimumSize: Math.min(1, Theme.controlHeight / Math.max(1, height))
                visible: policy === T.ScrollBar.AlwaysOn || (policy === T.ScrollBar.AsNeeded && size < 1)

                contentItem: Rectangle {
                    implicitWidth: Theme.spaceS
                    implicitHeight: Theme.controlHeight
                    radius: width / 2
                    color: scrollBar.pressed ? Theme.accent(control.palette)
                           : scrollBar.hovered ? Theme.ink(control.palette) : Theme.muted(control.palette)
                }

                background: Rectangle {
                    radius: width / 2
                    color: Theme.subtle(control.palette)
                }
            }
        }

        background: Rectangle {
            radius: Theme.radiusM
            color: Theme.raised(control.palette)
            border.width: 1
            border.color: Theme.line(control.palette)
        }
    }
}
