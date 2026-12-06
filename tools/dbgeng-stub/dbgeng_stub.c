/* Minimal stand-in for dbgeng.dll (Windows Debugger Engine).
 * Exports only DebugCreate, which just reports "interface not available".
 * Programs such as qBittorrent import it only for crash stack traces.
 * Original code, uses no Microsoft files. No headers, no imports. */

__declspec(dllexport) int DebugCreate(const void *interface_id, void **interface_out)
{
    (void)interface_id;
    if (interface_out)
        *interface_out = (void *)0;
    return (int)0x80004002; /* E_NOINTERFACE */
}

int DllMain(void *instance, unsigned int reason, void *reserved)
{
    (void)instance; (void)reason; (void)reserved;
    return 1; /* TRUE */
}