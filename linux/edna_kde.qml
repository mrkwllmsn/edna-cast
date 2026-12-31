// Edna's window on KDE Plasma. Everything it shows and does is in edna_kde.py's Backend, here called edna.
import QtCore
import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard

Kirigami.AbstractApplicationWindow {
    id: window

    required property QtObject edna

    title: "Edna"
    // As big as what is in it, and no bigger.
    minimumWidth: Kirigami.Units.gridUnit * 25
    maximumWidth: minimumWidth
    minimumHeight: column.implicitHeight + Kirigami.Units.gridUnit * 2
    maximumHeight: minimumHeight
    width: minimumWidth
    height: minimumHeight
    visible: true

    ColumnLayout {
        id: column
        anchors { left: parent.left; right: parent.right; top: parent.top; topMargin: Kirigami.Units.gridUnit }
        spacing: Kirigami.Units.gridUnit

        FormCard.FormCard {
            // KDE's controls tell of an edit before they store it, and storing it cuts the binding. So take changes, not
            // edits, and put a found TV's address in by hand (see Connections below).
            FormCard.FormTextFieldDelegate {
                id: address
                label: "TV address"
                enabled: window.edna.idle
                text: window.edna.host
                onTextChanged: window.edna.host = text
                onAccepted: if (share.enabled) share.clicked()
            }
            FormCard.FormDelegateSeparator {}
            FormCard.FormComboBoxDelegate {
                text: "Quality"
                enabled: window.edna.idle
                model: window.edna.qualities
                // Not onActivated, which misses the arrow keys. Until it is ready it reports the first in the list.
                property bool ready: false
                Component.onCompleted: {
                    currentIndex = window.edna.qualities.indexOf(window.edna.quality);
                    ready = true;
                }
                onCurrentIndexChanged: if (ready) window.edna.quality = window.edna.qualities[currentIndex]
            }
            FormCard.FormDelegateSeparator {}
            FormCard.FormSwitchDelegate {
                text: "Send sound"
                enabled: window.edna.idle
                checked: window.edna.sound
                onCheckedChanged: window.edna.sound = checked
            }
            FormCard.FormDelegateSeparator {}
            FormCard.FormSwitchDelegate {
                text: "Mute this computer while sharing"
                enabled: window.edna.idle && window.edna.sound
                checked: window.edna.tvOnly
                onCheckedChanged: window.edna.tvOnly = checked
            }
        }

        QQC2.Label {
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.gridUnit
            Layout.rightMargin: Kirigami.Units.gridUnit
            text: window.edna.status
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
        }

        QQC2.Button {
            id: share
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: Kirigami.Units.gridUnit * 14
            text: window.edna.idle ? "Share a window or screen" : "Stop"
            icon.name: window.edna.idle ? "video-display" : "media-playback-stop"
            enabled: !window.edna.idle || window.edna.host.trim().length > 0
            highlighted: window.edna.idle
            onClicked: window.edna.idle ? window.edna.start() : window.edna.stop()
        }

        QQC2.Button {
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: share.Layout.preferredWidth
            // Keeps its place while sharing, so the window doesn't jump.
            opacity: window.edna.idle ? 1 : 0
            enabled: window.edna.idle && window.edna.host.trim().length > 0
            text: "Play a video file"
            icon.name: "media-playback-start"
            onClicked: {
                if (window.edna.folder.toString())
                    files.currentFolder = window.edna.folder;
                files.open();
            }
        }
    }

    FileDialog {
        id: files
        title: "Play on the TV"
        nameFilters: ["Videos (*.mp4 *.m4v *.mkv *.webm *.mov *.avi *.mpg *.mpeg *.ts *.m2ts *.wmv *.flv *.ogv *.3gp)", "All files (*)"]
        onAccepted: window.edna.play(selectedFile)
    }

    Kirigami.PromptDialog {
        id: pairing

        property bool wrong
        property string tv
        property bool answered

        function finish(code) {
            if (!answered) {
                answered = true;
                window.edna.giveCode(code);
            }
        }

        title: wrong ? "That code wasn't right" : "Type the code on " + tv
        subtitle: wrong ? "Check the TV and try again." : "You only do this once. The TV will remember this computer."
        standardButtons: Kirigami.Dialog.NoButton
        showCloseButton: false
        preferredWidth: Kirigami.Units.gridUnit * 21
        customFooterActions: [
            Kirigami.Action {
                text: "Pair"
                icon.name: "dialog-ok"
                enabled: code.text.replace(/\D/g, "").length === 6
                onTriggered: {
                    pairing.finish(code.text);
                    pairing.close();
                }
            },
            Kirigami.Action {
                text: "Cancel"
                icon.name: "dialog-cancel"
                onTriggered: pairing.close()
            }
        ]
        onOpened: code.forceActiveFocus()
        onClosed: finish("")

        QQC2.TextField {
            id: code
            Accessible.name: "Code"
            Layout.fillWidth: true
            Layout.topMargin: Kirigami.Units.largeSpacing
            horizontalAlignment: TextInput.AlignHCenter
            font.pointSize: Kirigami.Theme.defaultFont.pointSize * 1.8
            maximumLength: 7
            inputMethodHints: Qt.ImhDigitsOnly
            onAccepted: if (pairing.customFooterActions[0].enabled) pairing.customFooterActions[0].trigger()
        }
    }

    Connections {
        target: window.edna
        function onChanged() {
            if (address.text !== window.edna.host)
                address.text = window.edna.host;
        }
        function onCodeWanted(tv, wrong) {
            pairing.tv = tv;
            pairing.wrong = wrong;
            pairing.answered = false;
            code.clear();
            pairing.open();
        }
        function onPresented() {
            window.show();
            window.raise();
            window.requestActivate();
        }
    }
}
