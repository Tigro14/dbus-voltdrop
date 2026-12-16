/*
** dbus-voltdrop : page "Chutes de tension" (Settings > Integrations > UI Plugins > VDrop)
** Données : com.victronenergy.voltdrop.dc (DeviceInstance 60, voir config.ini)
*/
import QtQuick
import Victron.VenusOS

Page {
	id: root

	title: "Chutes de tension"

	property int instance: 60
	readonly property string svc: BackendConnection.serviceUidFromName("com.victronenergy.voltdrop.dc", instance)
	property int cmdSeq: Math.floor(Date.now() / 1000) % 100000

	// --- seuils pour la jauge (doivent suivre [estimator] p_warn / p_alarm, sans référence x3)
	property real pWarn: 5.0
	property real pAlarm: 15.0

	readonly property color cOk: "#22c55e"
	readonly property color cWarn: "#f59e0b"
	readonly property color cAlarm: "#ef4444"
	readonly property color cLearn: "#64748b"
	readonly property color cIncoh: "#a855f7"
	readonly property color cCard: Theme.color_background_secondary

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

	VeQuickItem { id: status; uid: root.svc + "/Status" }
	VeQuickItem { id: statusText; uid: root.svc + "/StatusText" }
	VeQuickItem { id: sigma; uid: root.svc + "/SigmaMv" }
	VeQuickItem { id: sigmaRef; uid: root.svc + "/SigmaRefMv" }
	VeQuickItem { id: accepted; uid: root.svc + "/Accepted" }
	VeQuickItem { id: hasRef; uid: root.svc + "/HasRef" }
	VeQuickItem { id: fastActive; uid: root.svc + "/FastActive" }
	VeQuickItem { id: modelWarn; uid: root.svc + "/ModelWarning" }
	VeQuickItem { id: vbat; uid: root.svc + "/Battery/Voltage" }
	VeQuickItem { id: ibat; uid: root.svc + "/Battery/Current" }
	VeQuickItem { id: segCount; uid: root.svc + "/Segments/Count" }
	VeQuickItem { id: cmdItem; uid: root.svc + "/Control/Cmd" }

	Flickable {
		id: flick
		anchors.fill: parent
		anchors.leftMargin: Theme.geometry_page_content_horizontalMargin
		anchors.rightMargin: Theme.geometry_page_content_horizontalMargin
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
						color: status.valid ? root.stateColor(status.value) : Theme.color_font_secondary
						font.pixelSize: Theme.font_size_body2
						font.bold: true
						width: parent.width
						elide: Text.ElideRight
					}
					Text {
						text: "σ " + (root.num(sigma) ? root.fmt(sigma.value, 1) : "--") + " mV"
							  + (root.num(sigmaRef) ? " (réf " + root.fmt(sigmaRef.value, 1) + ")" : "")
							  + "  ·  retenus " + (root.num(accepted) ? root.fmt(accepted.value, 0) : "--") + " %"
							  + "  ·  réf. " + (hasRef.value === 1 ? "oui" : "non")
							  + "  ·  rapide " + (fastActive.value === 1 ? "actif" : "en attente")
						color: Theme.color_font_secondary
						font.pixelSize: Theme.font_size_caption
						width: parent.width
						elide: Text.ElideRight
					}
				}
				Text {
					id: batText
					anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
					horizontalAlignment: Text.AlignRight
					text: "Batterie\n" + (root.num(vbat) ? root.fmt(vbat.value, 2) : "--") + " V   "
						  + (root.num(ibat) ? root.fmtS(ibat.value, 1) : "--") + " A"
					color: Theme.color_font_primary
					font.pixelSize: Theme.font_size_caption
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
						readonly property string p: root.svc + "/Segment/" + index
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

						VeQuickItem { id: sName; uid: card.p + "/Name" }
						VeQuickItem { id: sKind; uid: card.p + "/Kind" }
						VeQuickItem { id: sV; uid: card.p + "/Voltage" }
						VeQuickItem { id: sI; uid: card.p + "/Current" }
						VeQuickItem { id: sDv; uid: card.p + "/Dv" }
						VeQuickItem { id: sR; uid: card.p + "/R" }
						VeQuickItem { id: sRStd; uid: card.p + "/RStd" }
						VeQuickItem { id: sRRef; uid: card.p + "/RRef" }
						VeQuickItem { id: sDRFast; uid: card.p + "/DRFast" }
						VeQuickItem { id: sPFast; uid: card.p + "/PFast" }
						VeQuickItem { id: sPNom; uid: card.p + "/PNom" }
						VeQuickItem { id: sState; uid: card.p + "/State" }
						VeQuickItem { id: sLatched; uid: card.p + "/Latched" }
						VeQuickItem { id: sStateNow; uid: card.p + "/StateNow" }

						Column {
							anchors { fill: parent; margins: 10 }
							spacing: 3

							Item {
								width: parent.width; height: 20
								Text {
									text: (sName.valid ? sName.value : "--") + (card.isCommon ? "  (commun)" : "")
									color: Theme.color_font_primary
									font.pixelSize: Theme.font_size_body1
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
										font.pixelSize: Theme.font_size_caption * 0.85
										font.bold: true
									}
								}
							}
							Text {
								text: "U " + (root.num(sV) ? root.fmt(sV.value, 2) : "--") + " V    I "
									  + (root.num(sI) ? root.fmtS(sI.value, 1) : "--") + " A"
									  + (card.isCommon ? "" : "    ΔU " + (root.num(sDv) ? root.fmtS(sDv.value * 1000, 0) : "--") + " mV")
								color: Theme.color_font_secondary
								font.pixelSize: Theme.font_size_caption
							}
							Text {
								text: "R " + (root.num(sR) ? root.fmt(sR.value, 2) : "--")
									  + (root.num(sRStd) ? " ±" + root.fmt(sRStd.value, 2) : "") + " mΩ"
									  + "  (réf " + (root.num(sRRef) ? root.fmt(sRRef.value, 2) : "--") + ")"
									  + "    ΔR " + (root.num(sDRFast) ? root.fmtS(sDRFast.value, 2) + " mΩ" : "--")
								color: Theme.color_font_primary
								font.pixelSize: Theme.font_size_caption
							}
							// jauge d'excès de dissipation (W), échelle 0..2 x seuil alarme
							Item {
								width: parent.width; height: 18
								Rectangle {
									id: track
									anchors { left: parent.left; right: pText.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
									height: 6; radius: 3
									color: Theme.color_gray3
									readonly property real full: root.pAlarm * 2
									Rectangle {
										height: parent.height; radius: 3
										width: Math.min(1, card.pShow / track.full) * parent.width
										color: card.pShow >= root.pAlarm ? root.cAlarm : (card.pShow >= root.pWarn ? root.cWarn : root.cOk)
									}
									Rectangle { x: parent.width * root.pWarn / track.full; width: 2; height: 12; anchors.verticalCenter: parent.verticalCenter; color: root.cWarn }
									Rectangle { x: parent.width * root.pAlarm / track.full; width: 2; height: 12; anchors.verticalCenter: parent.verticalCenter; color: root.cAlarm }
								}
								Text {
									id: pText
									anchors { right: parent.right; verticalCenter: parent.verticalCenter }
									width: 78
									horizontalAlignment: Text.AlignRight
									text: "P " + root.fmt(card.pShow, 1) + " W"
									color: Theme.color_font_primary
									font.pixelSize: Theme.font_size_caption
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
						property bool armed: false
						width: btnRow.bw
						height: 44
						radius: 8
						color: armed ? root.cWarn : (ma.pressed ? Theme.color_gray4 : root.cCard)
						border.width: 1
						border.color: Theme.color_gray5
						Text {
							anchors.centerIn: parent
							text: btn.armed ? "Confirmer ?" : btn.modelData.label
							color: btn.armed ? "black" : Theme.color_font_primary
							font.pixelSize: Theme.font_size_caption
							font.bold: btn.armed
						}
						Timer { id: disarm; interval: 3000; onTriggered: btn.armed = false }
						MouseArea {
							id: ma
							anchors.fill: parent
							onClicked: {
								if (btn.modelData.confirm && !btn.armed) {
									btn.armed = true
									disarm.restart()
									return
								}
								btn.armed = false
								disarm.stop()
								root.sendCmd(btn.modelData.cmd)
							}
						}
					}
				}
			}

			Text {
				width: parent.width
				wrapMode: Text.WordWrap
				text: "ΔR : écart à la référence (détection rapide). P : excès de dissipation estimé "
					  + "= ΔR × I² (au courant nominal du tronçon ou au courant réel). "
					  + "Repères : " + root.fmt(root.pWarn, 0) + " W avertissement, " + root.fmt(root.pAlarm, 0)
					  + " W alarme (x3 sans référence). Mémoriser la référence une fois l'installation "
					  + "saine et les R stabilisées (après quelques jours avec du soleil et des charges)."
				color: Theme.color_font_secondary
				font.pixelSize: Theme.font_size_caption * 0.9
			}
		}
	}
}
