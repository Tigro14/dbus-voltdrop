/*
** dbus-voltdrop : page "Chutes de tension" (Settings > Integrations > UI Plugins > VDrop)
** Données : com.victronenergy.voltdrop.dc (DeviceInstance 60, voir config.ini)
** Portée pour gui-v2 >= v1.4.0 : API Victron.GuiPlugins (PluginPage, PluginDataItem, PluginPalette).
** Un plugin gui-v2 >= 1.4 n'importe jamais Victron.VenusOS : ces types changent sans préavis.
*/
import QtQuick
import Victron.GuiPlugins

PluginPage {
	id: root

	title: "Chutes de tension"

	// Rien sur la page ne prend le focus au clavier (boutons souris/tactile uniquement).
	focusPolicy: Qt.NoFocus

	property int cmdSeq: Math.floor(Date.now() / 1000) % 100000

	// --- seuils pour la jauge (doivent suivre [estimator] p_warn / p_alarm, sans référence x3)
	property real pWarn: 5.0
	property real pAlarm: 15.0

	readonly property color cOk: PluginPalette.color_success
	readonly property color cWarn: PluginPalette.color_warning
	readonly property color cAlarm: PluginPalette.color_critical
	// shortcut: PluginPalette n'a ni violet ni gris ardoise; ces tons moyens restent lisibles en clair comme en sombre
	readonly property color cLearn: "#64748b"
	readonly property color cIncoh: "#a855f7"
	readonly property color cCard: PluginPalette.color_background_secondary

	readonly property bool portrait: PluginPalette.orientation === Qt.PortraitOrientation

	function stateColor(s) {
		switch (s) {
		case 1: return cOk
		case 2: return cWarn
		case 3: return cAlarm
		case 4: return cIncoh
		default: return cLearn
		}
	}
	function stateText(s) {
		switch (s) {
		case 1: return "OK"
		case 2: return "AVERTISSEMENT"
		case 3: return "ALARME"
		case 4: return "INCOHÉRENT"
		default: return "APPRENTISSAGE"
		}
	}
	function num(item) { return item.valid && item.value !== undefined && item.value !== null && !isNaN(item.value) }
	function fmt(v, d) { return Number(v).toFixed(d).replace(".", ",") }
	function fmtS(v, d) { return (v >= 0 ? "+" : "") + fmt(v, d) }
	function sendCmd(c) {
		cmdSeq = (cmdSeq + 1) % 100000
		cmdItem.setValue(cmdSeq + ":" + c + ":1")
	}

	// Le service du plugin, résolu sur D-Bus comme sur MQTT (console à distance).
	component VDropItem: PluginDataItem {
		serviceType: "voltdrop"
		deviceInstance: 60
	}

	VDropItem { id: status;     path: "/Status" }
	VDropItem { id: sigma;      path: "/SigmaMv" }
	VDropItem { id: sigmaRef;   path: "/SigmaRefMv" }
	VDropItem { id: accepted;   path: "/Accepted" }
	VDropItem { id: hasRef;     path: "/HasRef" }
	VDropItem { id: fastActive; path: "/FastActive" }
	VDropItem { id: modelWarn;  path: "/ModelWarning" }
	VDropItem { id: vbat;       path: "/Battery/Voltage" }
	VDropItem { id: ibat;       path: "/Battery/Current" }
	VDropItem { id: segCount;   path: "/Segments/Count" }
	VDropItem { id: cmdItem;    path: "/Control/Cmd" }

	PluginConfirmationDialog {
		id: confirmDlg
		property string cmd
		title: "Confirmer ?"
		acceptText: "Confirmer"
		rejectText: "Annuler"
		onAccepted: root.sendCmd(cmd)
	}

	Flickable {
		id: flick
		anchors.fill: parent
		anchors.leftMargin: root.portrait ? 16 : 24
		anchors.rightMargin: root.portrait ? 16 : 24
		contentHeight: col.height + 16
		clip: true

		Column {
			id: col
			width: parent.width
			spacing: 8
			topPadding: 6

			// ---------------------------------------------------------------- en-tête
			Rectangle {
				width: parent.width
				height: 64
				radius: 8
				color: root.cCard

				Rectangle {
					width: 8; radius: 4
					anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
					color: root.stateColor(status.valid ? status.value : 0)
				}
				Column {
					anchors { left: parent.left; leftMargin: 20; right: batText.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
					spacing: 2
					Text {
						text: status.valid ? root.stateText(status.value) + (modelWarn.value === 1 ? "  ·  modèle : σ anormale" : "")
										   : "Service absent (com.victronenergy.voltdrop.dc)"
						color: status.valid ? root.stateColor(status.value) : PluginPalette.color_font_secondary
						font.pixelSize: PluginPalette.font_size_medium
						font.bold: true
						width: parent.width
						elide: Text.ElideRight
					}
					PluginLabel {
						text: "σ " + (root.num(sigma) ? root.fmt(sigma.value, 1) : "--") + " mV"
							  + (root.num(sigmaRef) ? " (réf " + root.fmt(sigmaRef.value, 1) + ")" : "")
							  + "  ·  retenus " + (root.num(accepted) ? root.fmt(accepted.value, 0) : "--") + " %"
							  + "  ·  réf. " + (hasRef.value === 1 ? "oui" : "non")
							  + "  ·  rapide " + (fastActive.value === 1 ? "actif" : "en attente")
						color: PluginPalette.color_font_secondary
						fontSize: PluginPalette.font_size_small
						width: parent.width
						elide: Text.ElideRight
					}
				}
				PluginLabel {
					id: batText
					anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
					horizontalAlignment: Text.AlignRight
					text: "Batterie\n" + (root.num(vbat) ? root.fmt(vbat.value, 2) : "--") + " V   "
						  + (root.num(ibat) ? root.fmtS(ibat.value, 1) : "--") + " A"
					color: PluginPalette.color_font_primary
					fontSize: PluginPalette.font_size_small
				}
			}

			// ---------------------------------------------------------------- segments
			Grid {
				id: grid
				width: parent.width
				columns: width > 640 ? 2 : 1
				columnSpacing: 8
				rowSpacing: 8

				Repeater {
					model: segCount.valid ? segCount.value : 0

					delegate: Rectangle {
						id: card
						required property int index
						readonly property int st: sState.valid ? sState.value : 0
						readonly property bool isCommon: sKind.value === "common"
						// excès de dissipation affiché : max(rapide, lent à I_nom)
						readonly property real pShow: Math.max(root.num(sPFast) ? sPFast.value : 0,
															  root.num(sPNom) ? sPNom.value : 0)
						width: (grid.width - (grid.columns - 1) * grid.columnSpacing) / grid.columns
						height: 104
						radius: 8
						color: root.cCard
						border.width: st >= 2 ? 2 : 0
						border.color: root.stateColor(st)

						VDropItem { id: sName;     path: "/Segment/" + index + "/Name" }
						VDropItem { id: sKind;     path: "/Segment/" + index + "/Kind" }
						VDropItem { id: sV;        path: "/Segment/" + index + "/Voltage" }
						VDropItem { id: sI;        path: "/Segment/" + index + "/Current" }
						VDropItem { id: sDv;       path: "/Segment/" + index + "/Dv" }
						VDropItem { id: sR;        path: "/Segment/" + index + "/R" }
						VDropItem { id: sRStd;     path: "/Segment/" + index + "/RStd" }
						VDropItem { id: sRRef;     path: "/Segment/" + index + "/RRef" }
						VDropItem { id: sDRFast;   path: "/Segment/" + index + "/DRFast" }
						VDropItem { id: sPFast;    path: "/Segment/" + index + "/PFast" }
						VDropItem { id: sPNom;     path: "/Segment/" + index + "/PNom" }
						VDropItem { id: sState;    path: "/Segment/" + index + "/State" }
						VDropItem { id: sLatched;  path: "/Segment/" + index + "/Latched" }
						VDropItem { id: sStateNow; path: "/Segment/" + index + "/StateNow" }

						Column {
							anchors { fill: parent; margins: 10 }
							spacing: 3

							Item {
								width: parent.width; height: 20
								Text {
									text: (sName.valid ? sName.value : "--") + (card.isCommon ? "  (commun)" : "")
									color: PluginPalette.color_font_primary
									font.pixelSize: PluginPalette.font_size_medium
									font.bold: true
									elide: Text.ElideRight
									width: parent.width - chip.width - 8
								}
								Rectangle {
									id: chip
									anchors.right: parent.right
									height: 18; radius: 9
									width: chipText.implicitWidth + 14
									color: root.stateColor(card.st)
									Text {
										id: chipText
										anchors.centerIn: parent
										text: root.stateText(card.st)
											  + ((sLatched.valid && sLatched.value >= 0 && sStateNow.value !== card.st) ? " (mém.)" : "")
										color: "white"
										font.pixelSize: PluginPalette.font_size_small * 0.85
										font.bold: true
									}
								}
							}
							PluginLabel {
								text: "U " + (root.num(sV) ? root.fmt(sV.value, 2) : "--") + " V    I "
									  + (root.num(sI) ? root.fmtS(sI.value, 1) : "--") + " A"
									  + (card.isCommon ? "" : "    ΔU " + (root.num(sDv) ? root.fmtS(sDv.value * 1000, 0) : "--") + " mV")
								color: PluginPalette.color_font_secondary
								fontSize: PluginPalette.font_size_small
							}
							PluginLabel {
								text: "R " + (root.num(sR) ? root.fmt(sR.value, 2) : "--")
									  + (root.num(sRStd) ? " ±" + root.fmt(sRStd.value, 2) : "") + " mΩ"
									  + "  (réf " + (root.num(sRRef) ? root.fmt(sRRef.value, 2) : "--") + ")"
									  + "    ΔR " + (root.num(sDRFast) ? root.fmtS(sDRFast.value, 2) + " mΩ" : "--")
								color: PluginPalette.color_font_primary
								fontSize: PluginPalette.font_size_small
							}
							// jauge d'excès de dissipation (W), échelle 0..2 x seuil alarme
							Item {
								width: parent.width; height: 18
								Rectangle {
									id: track
									anchors { left: parent.left; right: pText.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
									height: 6; radius: 3
									color: PluginPalette.color_font_disabled
									readonly property real full: root.pAlarm * 2
									Rectangle {
										height: parent.height; radius: 3
										width: Math.min(1, card.pShow / track.full) * parent.width
										color: card.pShow >= root.pAlarm ? root.cAlarm : (card.pShow >= root.pWarn ? root.cWarn : root.cOk)
									}
									Rectangle { x: parent.width * root.pWarn / track.full; width: 2; height: 12; anchors.verticalCenter: parent.verticalCenter; color: root.cWarn }
									Rectangle { x: parent.width * root.pAlarm / track.full; width: 2; height: 12; anchors.verticalCenter: parent.verticalCenter; color: root.cAlarm }
								}
								PluginLabel {
									id: pText
									anchors { right: parent.right; verticalCenter: parent.verticalCenter }
									text: "P " + root.fmt(card.pShow, 1) + " W"
									color: PluginPalette.color_font_primary
									fontSize: PluginPalette.font_size_small
								}
							}
						}
					}
				}
			}

			// ---------------------------------------------------------------- commandes
			Row {
				id: btnRow
				spacing: 8
				width: parent.width
				readonly property real bw: (width - 3 * spacing) / 4

				Repeater {
					model: [
						{ label: "Mémoriser réf.", cmd: "ref", confirm: true },
						{ label: "Acquitter", cmd: "ack", confirm: false },
						{ label: "Effacer réf.", cmd: "clearref", confirm: true },
						{ label: "Réinitialiser", cmd: "reset", confirm: true }
					]
					delegate: Rectangle {
						id: btn
						required property var modelData
						width: btnRow.bw
						height: 44
						radius: 8
						color: ma.pressed ? Qt.darker(root.cCard, 1.15) : root.cCard
						border.width: 1
						border.color: PluginPalette.color_font_disabled
						PluginLabel {
							anchors.centerIn: parent
							text: btn.modelData.label
							fontSize: PluginPalette.font_size_small
						}
						MouseArea {
							id: ma
							anchors.fill: parent
							onClicked: {
								if (btn.modelData.confirm) {
									confirmDlg.cmd = btn.modelData.cmd
									confirmDlg.description = btn.modelData.label
									confirmDlg.open()
									return
								}
								root.sendCmd(btn.modelData.cmd)
							}
						}
					}
				}
			}

			PluginLabel {
				width: parent.width
				wrapMode: Text.WordWrap
				text: "ΔR : écart à la référence (détection rapide). P : excès de dissipation estimé "
					  + "= ΔR × I² (au courant nominal du tronçon ou au courant réel). "
					  + "Repères : " + root.fmt(root.pWarn, 0) + " W avertissement, " + root.fmt(root.pAlarm, 0)
					  + " W alarme (x3 sans référence). Mémoriser la référence une fois l'installation "
					  + "saine et les R stabilisées (après quelques jours avec du soleil et des charges)."
				color: PluginPalette.color_font_secondary
				fontSize: PluginPalette.font_size_small
			}
		}
	}
}
