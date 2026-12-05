#include "application_identity.h"

#include <QDir>
#include <QtTest>
#include <array>

using namespace gxde::platform::detail;

namespace {
HRESULT WINAPI unsupported(HWND, REFIID, void **) { return E_NOINTERFACE; }
HRESULT WINAPI denied(HWND, REFIID, void **) { return E_ACCESSDENIED; }
HRESULT WINAPI unimplemented(HWND, REFIID, void **) { return E_NOTIMPL; }
}

class TaskApplicationIdTest final : public QObject {
    Q_OBJECT
private slots:
    void optionalStoreFallsBackToProcessImage()
    {
        std::array<wchar_t, 32768> buf;
        const DWORD length = GetModuleFileNameW(nullptr, buf.data(), static_cast<DWORD>(buf.size()));
        QVERIFY(length > 0 && length < buf.size());
        const auto expected = QDir::fromNativeSeparators(QString::fromWCharArray(buf.data(), int(length)));
        for (WindowStoreQuery query : std::array<WindowStoreQuery, 4>{nullptr, unsupported, denied, unimplemented}) {
            QCOMPARE(QDir::fromNativeSeparators(taskApplicationId(nullptr, GetCurrentProcessId(), query)), expected);
            QVERIFY(taskApplicationId(nullptr, 0, query).isEmpty());
        }
    }
};

QTEST_APPLESS_MAIN(TaskApplicationIdTest)
#include "tst_application_identity.moc"
