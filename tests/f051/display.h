#pragma once
#include <QJsonObject>
#include <QPoint>
#include <memory>

// Separate native connection on the private display. All geometry below is server/WM state.
class DisplayProbe final {
public:
    DisplayProbe();
    ~DisplayProbe();
    bool wmReady() const;
    QJsonObject layout() const;
    QJsonObject client(qint64 xid, qint64 pid, const QJsonObject &controls) const;
    void move(qint64 xid, qint64 pid, QPoint request);
    void reserveRight(int pixels);
    void releaseReservation();
    void setCompact(bool compact);
private:
    struct State;
    std::unique_ptr<State> s;
};
