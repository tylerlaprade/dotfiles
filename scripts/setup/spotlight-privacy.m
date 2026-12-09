#import <Foundation/Foundation.h>

// System Settings uses these Metadata.framework calls. mdutil can only change whole volumes.
extern NSArray<NSString *> *_MDCopyExclusionList(void);
extern int _MDSetExclusion(NSString *path, unsigned int exclude);

int main(int argc, char *argv[]) {
    @autoreleasepool {
        NSArray<NSString *> *exclusions = _MDCopyExclusionList();
        if (!exclusions) {
            fputs("Spotlight did not return its Search Privacy list\n", stderr);
            return 1;
        }
        if (argc == 1) {
            for (NSString *path in exclusions) {
                puts(path.fileSystemRepresentation);
            }
            return 0;
        }
        NSFileManager *files = NSFileManager.defaultManager;
        int status = 0;
        for (int index = 1; index < argc; index++) {
            NSString *path = [files stringWithFileSystemRepresentation:argv[index] length:strlen(argv[index])];
            BOOL directory = NO;
            if (![files fileExistsAtPath:path isDirectory:&directory] || !directory ||
                [exclusions containsObject:path]) {
                continue;
            }
            int result = _MDSetExclusion(path, 1);
            if (result != 0 || ![_MDCopyExclusionList() containsObject:path]) {
                fprintf(stderr, "Spotlight did not save %s in Search Privacy (status %d)\n", argv[index], result);
                status = 1;
            } else {
                printf("Excluded %s from Spotlight\n", argv[index]);
            }
        }
        return status;
    }
}
