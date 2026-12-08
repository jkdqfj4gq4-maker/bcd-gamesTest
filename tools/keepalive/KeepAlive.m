// KeepAlive.m - loops a silent audio buffer so iOS treats the app as "playing audio"
// and doesn't suspend it in the background. Mixes with other audio (won't stop your music).
//
// Build (macOS with Xcode, or a macOS GitHub Actions runner):
//   xcrun -sdk iphoneos clang -arch arm64 -dynamiclib -fobjc-arc \
//     -framework Foundation -framework AVFoundation -miphoneos-version-min=14.0 \
//     KeepAlive.m -o KeepAlive.dylib
//   ldid -S KeepAlive.dylib        # ad-hoc sign (or let your sideloader re-sign it)
//
// The app it runs inside must have "audio" in UIBackgroundModes (Info.plist).

#import <Foundation/Foundation.h>
#import <AVFoundation/AVFoundation.h>

static AVAudioEngine *gEngine;
static AVAudioPlayerNode *gPlayer;

static void KAStart(void);

static void KAReset(NSNotification *n) {
    // Engine stops on route changes / interruptions / media-services reset: rebuild it.
    dispatch_async(dispatch_get_main_queue(), ^{
        [gPlayer stop];
        [gEngine stop];
        gPlayer = nil;
        gEngine = nil;
        KAStart();
    });
}

static void KAStart(void) {
    NSError *err = nil;
    AVAudioSession *s = [AVAudioSession sharedInstance];
    [s setCategory:AVAudioSessionCategoryPlayback
       withOptions:AVAudioSessionCategoryOptionMixWithOthers
             error:&err];
    [s setActive:YES error:&err];

    if (!gEngine) {
        gEngine = [AVAudioEngine new];
        gPlayer = [AVAudioPlayerNode new];
        [gEngine attachNode:gPlayer];
        AVAudioFormat *f = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:44100 channels:1];
        [gEngine connect:gPlayer to:gEngine.mainMixerNode format:f];
        AVAudioPCMBuffer *buf = [[AVAudioPCMBuffer alloc] initWithPCMFormat:f frameCapacity:44100];
        buf.frameLength = 44100;                       // one second of zeros = silence
        [gPlayer scheduleBuffer:buf atTime:nil options:AVAudioPlayerNodeBufferLoops completionHandler:nil];
    }
    if (!gEngine.isRunning) [gEngine startAndReturnError:&err];
    [gPlayer play];
    if (err) NSLog(@"[KeepAlive] %@", err);
}

__attribute__((constructor))
static void KAInit(void) {
    dispatch_async(dispatch_get_main_queue(), ^{
        NSNotificationCenter *c = [NSNotificationCenter defaultCenter];
        [c addObserverForName:AVAudioSessionInterruptionNotification object:nil queue:nil usingBlock:^(NSNotification *n) { KAReset(n); }];
        [c addObserverForName:AVAudioEngineConfigurationChangeNotification object:nil queue:nil usingBlock:^(NSNotification *n) { KAReset(n); }];
        [c addObserverForName:AVAudioSessionMediaServicesWereResetNotification object:nil queue:nil usingBlock:^(NSNotification *n) { KAReset(n); }];
        KAStart();
    });
}
