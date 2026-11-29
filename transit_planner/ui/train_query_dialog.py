# -*- coding: utf-8 -*-
"""国家铁路车次查询对话框：按「同站」过滤后的车次列表。

接口返回的是同城数据（查 上海虹桥→北京南 也会带出 上海 / 上海南 始发的车），
本对话框展示的是已按车站核对的同站车次，选定后由「添加行程」窗口填入车次与时刻表。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QAbstractItemView, QMessageBox, QHeaderView,
)

from ..providers.online import OnlineProviderError
from ..providers import railway


class TrainQueryDialog(QDialog):
    """查询某两站之间的国铁车次（只保留同站数据）。"""

    def __init__(self, parent=None, from_station: str = "", to_station: str = "",
                 date: str = ""):
        super().__init__(parent)
        self._journeys: list[railway.TrainJourney] = []
        self._date = (date or "").strip()
        self.setWindowTitle("国家铁路车次查询")
        self.resize(760, 520)
        self._build_ui(from_station, to_station)
        if from_station.strip() and to_station.strip():
            # 先让对话框显示出来，再在事件循环里查询（避免打开时看起来卡住）
            QTimer.singleShot(0, self._run_query)

    # ---------------- 界面 ----------------
    def _build_ui(self, from_station: str, to_station: str):
        root = QVBoxLayout(self)

        form = QGridLayout()
        form.addWidget(QLabel("起点站"), 0, 0)
        self.ed_from = QLineEdit(from_station)
        self.ed_from.setPlaceholderText("标准站名，如 上海虹桥")
        self.ed_from.returnPressed.connect(self._run_query)
        form.addWidget(self.ed_from, 0, 1)
        form.addWidget(QLabel("到达站"), 0, 2)
        self.ed_to = QLineEdit(to_station)
        self.ed_to.setPlaceholderText("标准站名，如 北京南")
        self.ed_to.returnPressed.connect(self._run_query)
        form.addWidget(self.ed_to, 0, 3)
        form.addWidget(QLabel("日期"), 0, 4)
        self.ed_date = QLineEdit(self._date)
        self.ed_date.setPlaceholderText("留空=今天")
        self.ed_date.setFixedWidth(110)
        form.addWidget(self.ed_date, 0, 5)
        self.btn_query = QPushButton("查询")
        self.btn_query.clicked.connect(self._run_query)
        form.addWidget(self.btn_query, 0, 6)
        root.addLayout(form)

        self.lbl_message = QLabel("输入起终点站名后查询；结果只含同站车次（已排除同城其它车站）。")
        self.lbl_message.setWordWrap(True)
        self.lbl_message.setStyleSheet("color:#666666;")
        root.addWidget(self.lbl_message)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["车次", "发站", "发时", "到站", "到时", "历时"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(lambda *_: self._accept_selected())
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        btns = QHBoxLayout()
        self.lbl_tip = QLabel("提示：同城其它车站的车次不会列出；如需查询，请直接输入那个车站的站名。")
        self.lbl_tip.setStyleSheet("color:#999999;font-size:8.5pt;")
        btns.addWidget(self.lbl_tip, 1)
        self.btn_ok = QPushButton("填入本段行程")
        self.btn_ok.setEnabled(False)
        self.btn_ok.setStyleSheet("font-weight:bold;min-width:110px;")
        self.btn_ok.clicked.connect(self._accept_selected)
        btns.addWidget(self.btn_ok)
        b_cancel = QPushButton("取消")
        b_cancel.clicked.connect(self.reject)
        btns.addWidget(b_cancel)
        root.addLayout(btns)

    # ---------------- 查询 ----------------
    def _set_message(self, text: str, error: bool = False):
        self.lbl_message.setText(text)
        self.lbl_message.setStyleSheet("color:#c0392b;" if error else "color:#666666;")

    def _run_query(self):
        from_st = self.ed_from.text().strip()
        to_st = self.ed_to.text().strip()
        if not from_st or not to_st:
            self._set_message("请填写起点站与到达站。", error=True)
            return
        self._date = self.ed_date.text().strip()
        self.btn_query.setEnabled(False)
        self._set_message("正在查询：先取同城车次，再逐车次核对停站以过滤为同站数据，请稍候…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        journeys: list[railway.TrainJourney] = []
        try:
            journeys = railway.query_trains(from_st, to_st, self._date)
        except OnlineProviderError as ex:
            self._fill_table([])
            self._set_message(str(ex), error=True)
            return
        except Exception as ex:  # 兜底：界面不裸奔
            self._fill_table([])
            self._set_message(f"查询失败：{ex}", error=True)
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_query.setEnabled(True)
        self._fill_table(journeys)
        if journeys:
            self._set_message(
                f"共 {len(journeys)} 班同站车次：{from_st} 出发 → {to_st} 到达"
                f"（已排除同城其它车站的车次）")
        else:
            self._set_message(
                f"未找到 {from_st} → {to_st} 的同站车次。"
                "请核对站名是否与铁路标准站名一致（如「上海虹桥」而不是「虹桥」），"
                "或该站当日无直达车。", error=True)

    def _fill_table(self, journeys: list[railway.TrainJourney]):
        self._journeys = list(journeys)
        self.table.setRowCount(0)
        for j in journeys:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, val in enumerate((j.train_no, j.from_station, j.depart,
                                     j.to_station, j.arrive, j.duration)):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r, c, item)
        if journeys:
            self.table.selectRow(0)   # 默认选中首班，方便直接「填入本段行程」
        self.btn_ok.setEnabled(bool(journeys))

    # ---------------- 选择 ----------------
    def _on_selection_changed(self):
        self.btn_ok.setEnabled(self.selected_journey() is not None)

    def selected_journey(self) -> railway.TrainJourney | None:
        r = self.table.currentRow()
        if r < 0 or r >= len(self._journeys):
            return None
        return self._journeys[r]

    def _accept_selected(self):
        if self.selected_journey() is None:
            QMessageBox.information(self, "提示", "请先选择一班车次。")
            return
        self.accept()
