#include "../backend_p.h"
#include <QTest>
#include <QThread>
using namespace gxde::platform;
using namespace gxde::platform::detail;
namespace {
class Latch final : public IEmergencyStop {
public:
    bool live=false, latched=false, canArm=true;
    Status arm() override { if (!canArm || latched) return {Code::Denied,{}}; live=true; return {}; }
    bool armed() const noexcept override { return live && !latched; }
    bool tripped() const noexcept override { return latched; }
    void trip() noexcept override { latched=true; }
};
class ChannelProbe final : public NativeChannel {
public:
    int mutations=0, closes=0; bool bound=false;
    std::function<void()> beforeRead;
    Status list(QList<ComputerWindow> &out) override { out.append({"ax:1","Editor","fixture",Channel::Accessibility}); return {}; }
    Status bind(const ComputerWindow &,LeaseLevel,const Permit &allow) override { if (!allow()) return {Code::Denied,{}}; bound=true; return {}; }
    void close() override { ++closes; bound=false; }
    Status inspect(QList<AccessibleNode> &out,const Permit &) override {
        out.append({"field",{},"text","Field",{},true,true}); if (beforeRead) beforeRead(); return {};
    }
    Status capture(QImage &,const Permit &) override { return {Code::Unsupported,{}}; }
    Status act(const Input &,const Permit &allow) override { if (!allow() || !bound) return {Code::Denied,{}}; ++mutations; return {}; }
};
struct Fixture {
    std::shared_ptr<Latch> stop=std::make_shared<Latch>();
    ChannelProbe *ch=nullptr;
    std::function<bool()> confirm=[]{return true;};
    int confirmations=0;
    std::unique_ptr<IComputerUseBackend> backend;
    QString lease;
    Fixture() {
        Channels channels; auto ptr=std::make_unique<ChannelProbe>(); ch=ptr.get(); channels.push_back(std::move(ptr));
        Consent consent{[](const auto &,auto,int){return true;}, [this](const auto &,const auto &){++confirmations;return confirm();}};
        backend=guardedBackend(stop,consent,std::move(channels));
    }
    Status grant(LeaseLevel level=LeaseLevel::Control,int ttl=5000) {return backend->acquire("ax:1",level,ttl,lease);}
    Status observe(){QList<AccessibleNode> out;return backend->inspect(lease,out);}
    Status click(){return backend->act(lease,{InputKind::ClickElement,"field",{},{}});}
};
}
class TestLease : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void readOnlyDoesNotArmOrMutate(){ Fixture f; QVERIFY(f.grant(LeaseLevel::Observe)); QVERIFY(f.observe()); QVERIFY(!f.stop->armed());
        QCOMPARE(f.click().code,Code::Denied); QCOMPARE(f.ch->mutations,0); QCOMPARE(f.confirmations,0); }
    void boundedConsent(){ Fixture f; QCOMPARE(f.grant(LeaseLevel::Control,0).code,Code::Invalid); QCOMPARE(f.grant(LeaseLevel::Control,300001).code,Code::Invalid);
        f.stop->canArm=false; QCOMPARE(f.grant().code,Code::Denied); QVERIFY(!f.ch->bound); QVERIFY(f.lease.isEmpty()); }
    void consumesObservationEvenOnRefusal(){ Fixture f; QVERIFY(f.grant()); QCOMPARE(f.click().code,Code::Invalid); QVERIFY(f.observe());
        f.confirm=[] {return false;}; QCOMPARE(f.click().code,Code::Denied); f.confirm=[]{return true;}; QCOMPARE(f.click().code,Code::Invalid);
        QVERIFY(f.observe()); QVERIFY(f.click()); QCOMPARE(f.click().code,Code::Invalid); QCOMPARE(f.ch->mutations,1); }
    void nestedReleaseAndReplacement(){ Fixture f; QVERIFY(f.grant()); const auto old=f.lease; QVERIFY(f.observe());
        f.confirm=[&]{ f.backend->release(old); return true; }; QCOMPARE(f.click().code,Code::Denied); QCOMPARE(f.ch->mutations,0); QCOMPARE(f.ch->closes,1);
        QVERIFY(f.grant()); QVERIFY(old!=f.lease); QList<AccessibleNode> out; QCOMPARE(f.backend->inspect(old,out).code,Code::Denied); }
    void deadlineDuringConsent(){ Fixture f; QVERIFY(f.grant(LeaseLevel::Control,40)); QVERIFY(f.observe()); f.confirm=[] { QThread::msleep(55); return true; };
        QCOMPARE(f.click().code,Code::Denied); QCOMPARE(f.ch->mutations,0); QCOMPARE(f.ch->closes,1); }
    void deadlineWithoutNextCall(){ Fixture f; QVERIFY(f.grant(LeaseLevel::Observe,30)); QTRY_COMPARE_WITH_TIMEOUT(f.ch->closes,1,400); QVERIFY(!f.ch->bound); }
    void stopDuringReadDiscardsContents(){ Fixture f; QVERIFY(f.grant()); f.ch->beforeRead=[&]{f.stop->trip();}; QList<AccessibleNode> out;
        QCOMPARE(f.backend->inspect(f.lease,out).code,Code::Stopped); QVERIFY(out.isEmpty()); QCOMPARE(f.ch->closes,1); QCOMPARE(f.grant().code,Code::Stopped); }
    void stopBetweenConfirmationAndDispatch(){ Fixture f; QVERIFY(f.grant()); QVERIFY(f.observe()); f.confirm=[&]{f.stop->trip();return true;};
        QCOMPARE(f.click().code,Code::Stopped); QCOMPARE(f.ch->mutations,0); QCOMPARE(f.ch->closes,1); }
};
QTEST_GUILESS_MAIN(TestLease)
#include "lease.moc"
