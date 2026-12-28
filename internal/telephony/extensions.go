package telephony

// HumanExtensionGlob is the exact SQLite pattern for human SIP extensions.
const HumanExtensionGlob = "100[1-8]"

func IsHumanExtension(extension string) bool {
	return len(extension) == 4 && extension >= "1001" && extension <= "1008"
}

func IsDemoExtension(extension string) bool {
	return extension == "9101" || extension == "9102"
}

func IsAgentCaller(extension string) bool {
	return IsHumanExtension(extension) || extension == "9101"
}
