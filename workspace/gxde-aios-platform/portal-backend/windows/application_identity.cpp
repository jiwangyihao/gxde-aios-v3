#include "application_identity.h"

#include <propsys.h>
#include <propkey.h>
#include <propvarutil.h>
#include <vector>

namespace gxde::platform::detail {
namespace {
// Shell32 is the documented provider. Importing a same-named export from
// Propsys can enter an unimplemented compatibility stub before an HRESULT exists.
struct ShellWindowStore {
    HMODULE module = LoadLibraryExW(L"shell32.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    WindowStoreQuery query = module ? reinterpret_cast<WindowStoreQuery>(
        reinterpret_cast<void *>(GetProcAddress(module, "SHGetPropertyStoreForWindow"))) : nullptr;
    ~ShellWindowStore() { if (module) FreeLibrary(module); }
};
} // namespace

WindowStoreQuery systemWindowStoreQuery()
{
    static const ShellWindowStore api;
    return api.query;
}

QString taskApplicationId(HWND window, DWORD pid, WindowStoreQuery query)
{
    IPropertyStore *store = nullptr;
    if (query && SUCCEEDED(query(window, IID_PPV_ARGS(&store))) && store) {
        PROPVARIANT value{};
        QString id;
        if (SUCCEEDED(store->GetValue(PKEY_AppUserModel_ID, &value)) && value.vt == VT_LPWSTR && value.pwszVal)
            id = QString::fromWCharArray(value.pwszVal);
        PropVariantClear(&value);
        store->Release();
        if (!id.isEmpty()) return id;
    }
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return {};
    std::vector<wchar_t> path(32768);
    DWORD length = static_cast<DWORD>(path.size());
    const BOOL ok = QueryFullProcessImageNameW(process, 0, path.data(), &length);
    CloseHandle(process);
    return ok ? QString::fromWCharArray(path.data(), static_cast<int>(length)) : QString{};
}
} // namespace gxde::platform::detail
