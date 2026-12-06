/* bass-stub: minimal stand-in for BASS.dll (un4seen audio library) for SA-MP's samp.dll under an emulator.
 * Every function SA-MP imports is present and just "fails" (returns 0 / NULL), so samp.dll loads but
 * its audio-stream and 3D-audio features are off. The game's own sound is unaffected (DirectSound).
 * Each stub pops the stdcall argument bytes (ret $N) so the caller's stack stays balanced.
 * Original code. No Windows headers, no CRT, no imports. */

#define STUB(name, bytes) \
    __asm__(".text\n.globl _" #name "\n_" #name ":\n\txorl %eax, %eax\n\txorl %edx, %edx\n\tret $" #bytes "\n");

STUB(BASS_SetEAXParameters, 16)      /* int env, float vol, float decay, float damp */
STUB(BASS_SetConfig, 8)              /* DWORD option, DWORD value */
STUB(BASS_SetConfigPtr, 8)           /* DWORD option, void *value */
STUB(BASS_Init, 20)                  /* int device, DWORD freq, DWORD flags, HWND win, const GUID *clsid */
STUB(BASS_Free, 0)
STUB(BASS_StreamFree, 4)             /* HSTREAM */
STUB(BASS_ChannelGetTags, 8)         /* DWORD handle, DWORD tags -> pointer */
STUB(BASS_StreamGetFilePosition, 8)  /* HSTREAM, DWORD mode -> QWORD (edx:eax) */
STUB(BASS_ChannelSetSync, 24)        /* DWORD handle, DWORD type, QWORD param, SYNCPROC*, void *user */
STUB(BASS_ChannelPlay, 8)            /* DWORD handle, BOOL restart */
STUB(BASS_StreamCreateURL, 20)       /* const char *url, DWORD offset, DWORD flags, DOWNLOADPROC*, void *user */
STUB(BASS_ChannelStop, 4)            /* DWORD handle */
STUB(BASS_Apply3D, 0)
STUB(BASS_ChannelSet3DPosition, 16)  /* DWORD handle, pos*, orient*, vel* */
STUB(BASS_ChannelSet3DAttributes, 28)/* handle, mode, min, max, iangle, oangle, outvol */
STUB(BASS_Set3DPosition, 16)         /* pos*, vel*, front*, top* */
STUB(BASS_Set3DFactors, 12)          /* float distf, float rollf, float doppf */

int __stdcall DllMain(void *instance, unsigned int reason, void *reserved)
{
    (void)instance; (void)reason; (void)reserved;
    return 1; /* TRUE */
}
