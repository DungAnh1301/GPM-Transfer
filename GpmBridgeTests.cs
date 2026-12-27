// Exercise toolbar routing with in-memory callbacks. No GPM process is needed.
using System;

internal static class GpmBridgeTests
{
    private static void Check(bool export, string label, string expected, int outcome)
    {
        int reads = 0, clicks = 0;
        int result = GpmBridge.RequestToolbar(export, id => {
            if (id != "lblSelectedProfileCount") throw new Exception("Unexpected label: " + id);
            reads++;
            return label;
        }, id => {
            if (id != expected) throw new Exception("Unexpected button: " + id);
            clicks++;
            return outcome;
        });
        if (reads != (export ? 1 : 0) || clicks != (expected == null ? 0 : 1) || result != outcome)
            throw new Exception("Incorrect toolbar action for label: " + label);
    }

    private static int Main()
    {
        try
        {
            foreach (var label in new[] { null, "", "0", "0 / 100", "1 / 100", "-1", "0 profiles đang chọn" })
                Check(true, label, null, GpmBridge.ChooseProfiles);
            foreach (var label in new[] { "1 profiles đang chọn", "30 profiles đang chọn", "100 profiles selected" })
                Check(true, label, "btnBulkExportProfiles", GpmBridge.Requested);
            Check(false, null, "btnImportProfile", GpmBridge.Requested);
            Check(false, "30", "btnImportProfile", GpmBridge.Busy);
            Check(true, "30", "btnBulkExportProfiles", GpmBridge.Uncertain);
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }
}
