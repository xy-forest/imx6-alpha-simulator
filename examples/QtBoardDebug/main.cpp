#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QFontDatabase>
#include <QFormLayout>
#include <QHostAddress>
#include <QLabel>
#include <QLineEdit>
#include <QNetworkDatagram>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QRegularExpression>
#include <QSerialPort>
#include <QSerialPortInfo>
#include <QSpinBox>
#include <QTcpServer>
#include <QTcpSocket>
#include <QUdpSocket>
#include <QVBoxLayout>

// The simulator maps the host ports to 8080/8081 in the ARM Linux guest.
#if defined(Q_OS_LINUX) && defined(__arm__)
constexpr int boardTcpPort = 8080;
constexpr int boardUdpPort = 8081;
#else
constexpr int boardTcpPort = 18080;
constexpr int boardUdpPort = 18081;
#endif

class DebugWindow : public QWidget
{
public:
    DebugWindow()
    {
        setWindowTitle(QStringLiteral("串口与网络调试助手"));
        resize(540, 520);

        transport.addItems({QStringLiteral("TCP 客户端"), QStringLiteral("TCP 服务端"),
                            QStringLiteral("UDP"), QStringLiteral("串口"),
                            QStringLiteral("虚拟串口（TCP 接入）")});
        host.setText(QStringLiteral("127.0.0.1"));
        remotePort.setRange(1, 65535);
        remotePort.setValue(boardTcpPort);
        localPort.setRange(0, 65535);
        localPort.setSpecialValueText(QStringLiteral("自动"));
        serialPort.setEditable(true);
        for (const auto &port : QSerialPortInfo::availablePorts())
            serialPort.addItem(port.systemLocation());
        serialPort.setEditText(QString());
        baud.setEditable(true);
        baud.addItems({QStringLiteral("9600"), QStringLiteral("19200"),
                       QStringLiteral("57600"), QStringLiteral("115200")});
        baud.setCurrentText(QStringLiteral("115200"));
        dataBits.addItems({QStringLiteral("5"), QStringLiteral("6"), QStringLiteral("7"), QStringLiteral("8")});
        dataBits.setCurrentText(QStringLiteral("8"));
        parity.addItems({QStringLiteral("无"), QStringLiteral("奇"), QStringLiteral("偶")});
        stopBits.addItems({QStringLiteral("1"), QStringLiteral("2")});
        status.setText(QStringLiteral("未连接"));

        networkOptions = new QWidget;
        auto *network = new QFormLayout(networkOptions);
        network->setContentsMargins(0, 0, 0, 0);
        network->addRow(QStringLiteral("地址"), &host);
        network->addRow(QStringLiteral("端口"), &remotePort);
        network->addRow(QStringLiteral("UDP 本地端口"), &localPort);
        serialOptions = new QWidget;
        auto *line = new QFormLayout(serialOptions);
        line->setContentsMargins(0, 0, 0, 0);
        line->addRow(QStringLiteral("串口设备"), &serialPort);
        line->addRow(QStringLiteral("波特率"), &baud);
        auto *format = new QHBoxLayout;
        format->addWidget(&dataBits);
        format->addWidget(&parity);
        format->addWidget(&stopBits);
        line->addRow(QStringLiteral("数据位／校验／停止位"), format);

        auto *layout = new QVBoxLayout(this);
        auto *top = new QHBoxLayout;
        top->addWidget(&transport, 1);
        top->addWidget(&connection);
        layout->addLayout(top);
        layout->addWidget(networkOptions);
        layout->addWidget(serialOptions);
        layout->addWidget(&status);
        log.setReadOnly(true);
        log.setLineWrapMode(QPlainTextEdit::WidgetWidth);
        log.setMaximumBlockCount(500);
        log.setFont(QFontDatabase::systemFont(QFontDatabase::FixedFont));
        layout->addWidget(&log, 1);
        auto *commands = new QHBoxLayout;
        addCommand(commands, QStringLiteral("开灯和蜂鸣器"), "LED ON\n");
        addCommand(commands, QStringLiteral("关灯和蜂鸣器"), "LED OFF\n");
        addCommand(commands, QStringLiteral("读取状态"), "STATE\n");
        layout->addLayout(commands);
        auto *input = new QHBoxLayout;
        message.setPlaceholderText(QStringLiteral("发送内容"));
        input->addWidget(&message, 1);
        input->addWidget(&send);
        layout->addLayout(input);
        auto *options = new QHBoxLayout;
        newline.setChecked(true);
        options->addWidget(&sendHex);
        options->addWidget(&receiveHex);
        options->addWidget(&newline);
        options->addStretch();
        options->addWidget(&clear);
        layout->addLayout(options);

        connect(&transport, QOverload<int>::of(&QComboBox::currentIndexChanged), this, [this](int mode) {
            closeLink();
            networkOptions->setVisible(mode != Serial);
            serialOptions->setVisible(mode == Serial);
            localPort.setEnabled(mode == Udp);
            remotePort.setValue(mode == Udp ? boardUdpPort : boardTcpPort);
        });
        connect(&connection, &QPushButton::clicked, this, [this] {
            if (active)
                closeLink();
            else
                openLink();
        });
        connect(&send, &QPushButton::clicked, this, [this] { sendInput(); });
        connect(&message, &QLineEdit::returnPressed, &send, &QPushButton::click);
        connect(&clear, &QPushButton::clicked, &log, &QPlainTextEdit::clear);
        connect(&tcp, &QTcpSocket::connected, this, [this] { updateLink(true, QStringLiteral("已连接")); });
        connect(&tcp, &QTcpSocket::disconnected, this, [this] { closeLink(); });
#if QT_VERSION >= QT_VERSION_CHECK(5, 15, 0)
        connect(&tcp, &QTcpSocket::errorOccurred, this, [this](QAbstractSocket::SocketError) { tcpError(); });
#else
        connect(&tcp, QOverload<QAbstractSocket::SocketError>::of(&QTcpSocket::error),
                this, [this](QAbstractSocket::SocketError) { tcpError(); });
#endif
        connect(&tcp, &QTcpSocket::readyRead, this, [this] { append(QStringLiteral("收"), tcp.readAll(), receiveHex.isChecked()); });
        connect(&serial, &QSerialPort::readyRead, this, [this] { append(QStringLiteral("收"), serial.readAll(), receiveHex.isChecked()); });
        connect(&serial, &QSerialPort::errorOccurred, this, [this](QSerialPort::SerialPortError error) {
            if (active && (error == QSerialPort::ResourceError || error == QSerialPort::ReadError))
                fail(serial.errorString());
        });
        connect(&udp, &QUdpSocket::readyRead, this, [this] {
            while (udp.hasPendingDatagrams())
                append(QStringLiteral("收"), udp.receiveDatagram().data(), receiveHex.isChecked());
        });
        connect(&listener, &QTcpServer::newConnection, this, [this] {
            while (listener.hasPendingConnections()) {
                auto *next = listener.nextPendingConnection();
                if (client) {
                    next->disconnectFromHost();
                    next->deleteLater();
                    continue;
                }
                client = next;
                updateLink(true, QStringLiteral("客户端已连接"));
                connect(next, &QTcpSocket::readyRead, this, [this, next] {
                    append(QStringLiteral("收"), next->readAll(), receiveHex.isChecked());
                });
                connect(next, &QTcpSocket::disconnected, this, [this, next] {
                    if (client == next) {
                        client = nullptr;
                        updateLink(listener.isListening(), QStringLiteral("等待客户端"));
                    }
                    next->deleteLater();
                });
            }
        });
        serialOptions->hide();
        localPort.setEnabled(false);
        updateLink(false, QStringLiteral("未连接"));
    }

    ~DebugWindow() override
    {
        closeLink();
    }

private:
    enum { TcpClient, TcpServer, Udp, Serial, VirtualSerial };
    void addCommand(QHBoxLayout *row, const QString &title, const QByteArray &data)
    {
        auto *button = new QPushButton(title);
        connect(button, &QPushButton::clicked, this, [this, data] { write(data, false); });
        row->addWidget(button);
        commands.append(button);
    }

    void updateLink(bool opened, const QString &description)
    {
        active = opened;
        status.setText(description);
        connection.setText(active ? QStringLiteral("关闭") : QStringLiteral("打开"));
        const int mode = transport.currentIndex();
        const bool writable = (mode == TcpServer && client) || (mode == Udp && udp.state() == QAbstractSocket::BoundState)
            || (mode == Serial && serial.isOpen()) || tcp.state() == QAbstractSocket::ConnectedState;
        send.setEnabled(writable);
        for (auto *button : commands)
            button->setEnabled(writable);
    }

    void closeLink()
    {
        if (closing)
            return;
        closing = true;
        listener.close();
        if (client) {
            client->disconnect(this);
            client->abort();
            client->deleteLater();
            client = nullptr;
        }
        tcp.abort();
        udp.close();
        serial.close();
        updateLink(false, QStringLiteral("未连接"));
        closing = false;
    }

    void fail(const QString &reason)
    {
        closeLink();
        status.setText(reason);
    }

    void tcpError()
    {
        if (!closing && tcp.error() != QAbstractSocket::RemoteHostClosedError)
            fail(tcp.errorString());
    }

    void openLink()
    {
        const int mode = transport.currentIndex();
        if (mode == Serial) {
            bool valid = false;
            const int speed = baud.currentText().toInt(&valid);
            if (!valid || speed < 1 || serialPort.currentText().trimmed().isEmpty()) {
                status.setText(QStringLiteral("请填写串口设备和有效波特率"));
                return;
            }
            serial.setPortName(serialPort.currentText().trimmed());
            const QSerialPort::Parity values[] = {QSerialPort::NoParity, QSerialPort::OddParity, QSerialPort::EvenParity};
            if (!serial.setBaudRate(speed) || !serial.setDataBits(QSerialPort::DataBits(dataBits.currentText().toInt()))
                || !serial.setParity(values[parity.currentIndex()])
                || !serial.setStopBits(stopBits.currentIndex() == 0 ? QSerialPort::OneStop : QSerialPort::TwoStop)
                || !serial.setFlowControl(QSerialPort::NoFlowControl)
                || !serial.open(QIODevice::ReadWrite)) {
                fail(serial.errorString());
                return;
            }
            updateLink(true, QStringLiteral("串口已打开"));
            return;
        }
        const auto address = host.text().trimmed();
        if (mode == TcpServer || mode == Udp) {
            if (!peer.setAddress(address)) {
                status.setText(QStringLiteral("请输入有效的 IP 地址"));
                return;
            }
            if (mode == TcpServer) {
                if (!listener.listen(peer, remotePort.value()))
                    fail(listener.errorString());
                else
                    updateLink(true, QStringLiteral("等待客户端"));
                return;
            }
            if (!udp.bind(peer.protocol() == QAbstractSocket::IPv6Protocol ? QHostAddress::AnyIPv6 : QHostAddress::AnyIPv4,
                          quint16(localPort.value())))
                fail(udp.errorString());
            else
                updateLink(true, QStringLiteral("UDP 已打开，本地端口 %1").arg(udp.localPort()));
            return;
        }
        updateLink(true, QStringLiteral("正在连接"));
        tcp.connectToHost(address, remotePort.value());
    }

    void sendInput()
    {
        if (sendHex.isChecked()) {
            QString value = message.text();
            value.remove(QRegularExpression(QStringLiteral("\\s")));
            static const QRegularExpression valid(QStringLiteral("^(?:[0-9A-Fa-f]{2})+$"));
            if (!valid.match(value).hasMatch()) {
                status.setText(QStringLiteral("HEX 需输入成对的十六进制数字"));
                return;
            }
            write(QByteArray::fromHex(value.toLatin1()), true);
        } else if (!message.text().isEmpty()) {
            QByteArray data = message.text().toUtf8();
            if (newline.isChecked())
                data += '\n';
            write(data, false);
        }
    }

    void append(const QString &direction, const QByteArray &data, bool hex)
    {
        const auto content = hex ? QString::fromLatin1(data.toHex(' ')) : QString::fromUtf8(data).trimmed();
        log.appendPlainText(direction + QStringLiteral("  ") + content);
    }

    void write(const QByteArray &data, bool hex)
    {
        const int mode = transport.currentIndex();
        qint64 written = -1;
        if (mode == Udp)
            written = udp.writeDatagram(data, peer, quint16(remotePort.value()));
        else if (mode == TcpServer && client)
            written = client->write(data);
        else if (mode == Serial)
            written = serial.write(data);
        else if (mode == TcpClient || mode == VirtualSerial)
            written = tcp.write(data);
        if (written == data.size())
            append(QStringLiteral("发"), data, hex);
        else
            status.setText(QStringLiteral("发送失败，请检查连接"));
    }

    QComboBox transport, serialPort, baud, dataBits, parity, stopBits;
    QLineEdit host, message;
    QSpinBox remotePort, localPort;
    QLabel status;
    QPlainTextEdit log;
    QPushButton connection{QStringLiteral("打开")}, send{QStringLiteral("发送")}, clear{QStringLiteral("清空")};
    QCheckBox sendHex{QStringLiteral("HEX 发送")}, receiveHex{QStringLiteral("HEX 接收")},
              newline{QStringLiteral("文本加换行")};
    QWidget *networkOptions = nullptr;
    QWidget *serialOptions = nullptr;
    QList<QPushButton *> commands;
    QTcpSocket tcp;
    QTcpServer listener;
    QTcpSocket *client = nullptr;
    QUdpSocket udp;
    QSerialPort serial;
    QHostAddress peer;
    bool active = false;
    bool closing = false;
};

int main(int argc, char *argv[])
{
    QApplication app(argc, argv);
    DebugWindow window;
    window.show();
    return app.exec();
}
