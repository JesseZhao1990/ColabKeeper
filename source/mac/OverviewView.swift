import Charts
import SwiftUI

struct StatTile: View {
    var title: String
    var value: String
    var unit: String = ""
    var detail: String
    var color: Color = .primary
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.callout).foregroundStyle(.secondary)
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(value).font(.system(size: 30, weight: .bold, design: .rounded)).foregroundStyle(color)
                    .monospacedDigit()
                if !unit.isEmpty { Text(unit).font(.callout).foregroundStyle(.secondary) }
            }
            Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(2)
        }
        .padding(16)
        .frame(maxWidth: .infinity, minHeight: 112, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 12).fill(Theme.card))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
    }
}

struct OverviewView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        let tick = store.tick
        let ccu = tick?.ccu
        let next = tick?.forecast?.next
        PageScaffold(title: "概览", subtitle: subtitle) {
            Button {
                store.refresh()
            } label: {
                Label("刷新", systemImage: "arrow.clockwise")
            }
            .disabled(store.refreshing)
        } content: {
                HStack(spacing: 14) {
                    StatTile(
                        title: "剩余计算单元", value: Fmt.units(ccu?.balance ?? 0), unit: "单元",
                        detail: hoursOnT4, color: Theme.accent)
                    StatTile(
                        title: "当前消耗",
                        value: Fmt.rate(ccu?.rate ?? 0), unit: "单元/小时",
                        detail: (ccu?.count ?? 0) > 0 ? "\(ccu?.count ?? 0) 台运行时在运行" : "没有运行时在计费")
                    StatTile(
                        title: "最近到期",
                        value: next.map { Fmt.units($0.units) } ?? "—", unit: next == nil ? "" : "单元",
                        detail: next.map { "\(Fmt.daysLeft($0.expiresAt))（\(Fmt.date($0.expiresAt))）过期" }
                            ?? "设置订阅或记录发放后可预测",
                        color: expiryColor(next))
                    StatTile(
                        title: "近 30 天用掉",
                        value: Fmt.units(tick?.usage?.month ?? 0), unit: "单元",
                        detail: "近 7 天 \(Fmt.units(tick?.usage?.week ?? 0)) 单元")
                }

                if let alerts = tick?.alerts, !alerts.isEmpty {
                    VStack(spacing: 8) {
                        ForEach(alerts) { AlertRow(alert: $0) }
                    }
                }

                HStack(alignment: .top, spacing: 14) {
                    expiryCard.frame(maxWidth: .infinity)
                    balanceCard.frame(maxWidth: .infinity)
                }
                estimatesCard
        }
    }

    var subtitle: String {
        guard let account = store.tick?.account else { return "Colab 计算单元总览" }
        return [account.email, account.tierLabel].compactMap { $0 }.joined(separator: " · ")
    }

    var hoursOnT4: String {
        guard let t4 = store.tick?.estimates?.first(where: { $0.id == "T4" }) else { return "" }
        return "够 T4 跑约 \(Fmt.hours(t4.hours))"
    }

    func expiryColor(_ chunk: Chunk?) -> Color {
        guard let chunk else { return .secondary }
        let days = (chunk.expiresAt - (Fmt.reference ?? Date().timeIntervalSince1970)) / 86400
        if days <= 3 { return .red }
        if days <= Double(store.config?.reminders.expiryDays ?? 14) { return .orange }
        return .primary
    }

    func barColor(_ chunk: Chunk) -> Color {
        let color = expiryColor(chunk)
        return color == .primary ? Theme.accent.opacity(0.3) : color.opacity(0.8)
    }

    var expiryCard: some View {
        let fc = store.tick?.forecast
        let total = max(1, (fc?.chunks.map(\.units).reduce(0, +) ?? 0) + (fc?.unknownUnits ?? 0))
        return Card("到期时间表", trailing: AnyView(Button("记录发放…") { store.page = .settings }.buttonStyle(.link))) {
            if let fc, !fc.chunks.isEmpty || fc.unknownUnits > 0 {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(fc.chunks) { chunk in
                        HStack(spacing: 10) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(Fmt.date(chunk.expiresAt) + " 过期").font(.callout.weight(.medium))
                                Text("\(Fmt.daysLeft(chunk.expiresAt)) · \(chunk.sourceLabel)")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            .frame(width: 140, alignment: .leading)
                            GeometryReader { geo in
                                RoundedRectangle(cornerRadius: 4)
                                    .fill(barColor(chunk))
                                    .frame(width: max(6, geo.size.width * chunk.units / total))
                            }
                            .frame(height: 10)
                            Text(Fmt.units(chunk.units)).monospacedDigit().frame(width: 52, alignment: .trailing)
                        }
                    }
                    if fc.unknownUnits > 0.5 {
                        Text("另有 \(Fmt.units(fc.unknownUnits)) 单元来源未知，到期日无法推算。可以在「设置」里记录那次发放。")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Text("计算单元发放后 90 天过期，先发的先用。").font(.caption2).foregroundStyle(.tertiary)
                }
            } else {
                Text("还不知道这些单元是什么时候发放的。在「设置」里填写订阅的每月发放日，或手动记录一次赠送，就能算出到期时间。")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    var balanceCard: some View {
        Card("余额走势（30 天）") {
            if let series = store.tick?.series, series.count >= 2 {
                Chart(series) { point in
                    AreaMark(x: .value("日期", point.date), y: .value("余额", point.balance))
                        .foregroundStyle(Theme.accent.opacity(0.15))
                    LineMark(x: .value("日期", point.date), y: .value("余额", point.balance))
                        .foregroundStyle(Theme.accent)
                        .interpolationMethod(.monotone)
                }
                .chartXAxis {
                    AxisMarks(values: .automatic(desiredCount: 4)) { _ in
                        AxisGridLine()
                        AxisValueLabel(format: .dateTime.month(.defaultDigits).day())
                    }
                }
                .frame(height: 170)
            } else {
                Text("算力管家每次刷新都会记一笔余额，过一两天这里就会出现走势。")
                    .font(.callout).foregroundStyle(.secondary).frame(height: 60, alignment: .topLeading)
            }
        }
    }

    var estimatesCard: some View {
        Card("这些余额够跑多久") {
            Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 8) {
                GridRow {
                    Text("类型").foregroundStyle(.secondary)
                    Text("显存").foregroundStyle(.secondary)
                    Text("消耗（单元/小时）").foregroundStyle(.secondary)
                    Text("可运行").foregroundStyle(.secondary)
                    Text("")
                }
                .font(.caption)
                Divider().gridCellColumns(5)
                ForEach(store.tick?.estimates ?? []) { row in
                    GridRow {
                        Text(row.label).font(.callout.weight(.medium))
                        Text(row.memory.isEmpty ? "—" : row.memory).foregroundStyle(.secondary)
                        HStack(spacing: 6) {
                            Text("≈ \(String(format: "%g", row.rate))").monospacedDigit()
                            Badge(text: row.source == "measured" ? "实测" : "参考", color: row.source == "measured" ? .green : .secondary)
                        }
                        Text(Fmt.hours(row.hours)).monospacedDigit()
                        Button("启动") { store.start(row.id, highMem: false, name: "", openConsole: true) }
                            .controlSize(.small)
                            .disabled(store.startingAccel != nil || !store.signedIn)
                    }
                }
            }
            Text("参考值来自公开资料，谷歌会调整；某种型号单独运行过一次后，这里会换成 Colab 实际报告的速率。")
                .font(.caption2).foregroundStyle(.tertiary)
        }
    }
}
