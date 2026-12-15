// Do not expose any name text. Capture only the presence of the two opaque
// definition fields and a digest over every OTHER typed instance field.
static partial class LegacyProbe
{
    sealed record FieldMask(int[] Slots, bool Corresponds, int OtherKeys, string Digest);
    sealed partial class Observation
    {
        public FieldMask? InitialNames { get; set; }
        public FieldMask? FinalNames { get; set; }
    }

    static FieldMask Names(CardInstance source)
    {
        var fields = source.CustomJson;
        var rest = fields.Where(kv => kv.Key != "customName1" && kv.Key != "customName2")
            .OrderBy(kv => kv.Key, StringComparer.Ordinal)
            .Select(kv => new { kv.Key, kv.Value, Type = fields.TypeOf(kv.Key) }).ToArray();
        var slots = new List<int>();
        bool confirmed = true;
        foreach (var (key, slot, value) in new [] {
            ("customName1",119,source.Definition.CustomName1),
            ("customName2",120,source.Definition.CustomName2) })
        {
            var exists = fields.TryGetValue(key, out var current);
            if (exists) slots.Add(slot);
            bool declared = !string.IsNullOrEmpty(value) && !value.Equals("None",StringComparison.OrdinalIgnoreCase);
            confirmed &= exists == declared && (!exists || value == current);
        }
        return new FieldMask(slots.ToArray(), confirmed, rest.Length,
            Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(rest))));
    }
}
