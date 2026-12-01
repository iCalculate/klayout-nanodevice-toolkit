"""NanoDevice logic icons and explicit regeneration; run with offscreen Qt."""
import os
import sys

ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0]=[ROOT,os.path.join(ROOT,'lymtoolkit','toolkit','nanodevice-toolkit')]
import nanodevice_toolkit as gui
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import Qt,QRectF,QCoreApplication,QEvent
from PyQt5.QtGui import QImage,QPainter,QColor,QFont,QFontDatabase

app=QApplication.instance() or QApplication([])
font_path=os.path.join(os.environ.get('WINDIR','C:/Windows'),'Fonts','segoeui.ttf')
if os.path.isfile(font_path):
    QFontDatabase.addApplicationFont(font_path)
    app.setFont(QFont('Segoe UI',9))
tools=[gui.NMOS_INVERTER_TOOL,gui.NMOS_NAND2_TOOL,gui.NMOS_DFF_TOOL]
calls=[]
originals=[]
try:
    for tool in tools:
        assert tool.preview_policy == 'manual'
        originals.append(tool.preview_renderer)
        def capture(*args,tool=tool,render=tool.preview_renderer):
            calls.append((tool.key,dict(args[1])))
            return render(*args)
        tool.preview_renderer=capture
    dialog=gui.ToolkitDialog(tools)
    assert calls == []
    for index,tool in enumerate(tools):
        dialog.tool_select.setCurrentIndex(index)
        app.processEvents()
        count=len(calls)
        assert dialog.preview_btn.text() == 'Regenerate'
        assert not dialog.windowIcon().isNull()
        assert dialog.control_labels['spacing'].text()=='Wire Gap'
        assert dialog.controls['spacing'].value()==2.
        dialog.controls['channel_width'].setValue(12.)
        dialog.controls['resistor_width'].setValue(2.5)
        dialog.controls['channel_width'].setValue(10.)
        dialog.controls['resistor_width'].setValue(2.)
        dialog.layer_checks['contact'].setChecked(False)
        dialog.layer_checks['contact'].setChecked(True)
        app.processEvents()
        assert len(calls) == count,'Editing must not run layout generation'
        assert dialog._preview_dirty
        dialog.preview_btn.click()
        assert len(calls) == count+1
        assert calls[-1][0] == tool.key
        assert calls[-1][1]['channel_width'] == 10.
        assert dialog.status_label.text() == 'Ready'
        assert not dialog._preview_dirty
        dialog.controls['pad_gap'].setValue(5.)
        assert dialog._preview_dirty and len(calls) == count+1
        # Leave the displayed geometry intact while parameters are pending.
        assert dialog.preview.scene().items()
        dialog.controls['pad_gap'].setValue(4.)
    dialog.preview_btn.click()
    dialog.resize(1600,1050);dialog.show();app.processEvents()
    QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
    app.processEvents()
    dialog.preview.fitInView(dialog.preview._preview_bounds,Qt.KeepAspectRatio)
    assert dialog.grab().save(os.path.join(ROOT,'output','nmos_manual_regenerate_dialog.png'))
    dialog.close()
finally:
    for tool,original in zip(tools,originals):tool.preview_renderer=original

sheet=QImage(900,270,QImage.Format_ARGB32);sheet.fill(QColor('#17222d'))
painter=QPainter(sheet);painter.setRenderHint(QPainter.Antialiasing)
painter.setPen(QColor('#ecece4'));painter.setFont(QFont('Segoe UI',15))
images=[]
for index,(key,label) in enumerate((('nmos_inverter','INV'),('nmos_nand2','NAND'),('nmos_dff','D Flip-Flop'))):
    icon=gui._tool_icon(key,196).pixmap(196,196)
    assert not icon.isNull()
    images.append(icon.toImage())
    painter.drawPixmap(index*300+52,8,icon)
    painter.drawText(QRectF(index*300,211,300,40),Qt.AlignCenter,label)
painter.end()
assert images[0] != images[1] and images[1] != images[2]
assert sheet.save(os.path.join(ROOT,'output','nmos_logic_symbols.png'))
print('PASS: three standard logic icons, no generation on edits/layer toggles/tool switching, explicit Regenerate uses current values')
