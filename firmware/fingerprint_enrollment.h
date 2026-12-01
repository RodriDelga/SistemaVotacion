#pragma once

#include <Adafruit_Fingerprint.h>

namespace voterEnrollment {

inline void printError(const char* reason) {
    Serial.print("ALTA1 ERROR ");
    Serial.println(reason);
}

inline bool readSlot(uint16_t maximum, uint16_t& slot) {
    unsigned long started = millis();
    uint32_t value = 0;
    bool hasDigits = false;
    while (millis() - started < 8000) {
        if (!Serial.available()) {
            delay(10);
            continue;
        }
        char character = Serial.read();
        if (character == '\r') continue;
        if (character == '\n') {
            slot = static_cast<uint16_t>(value);
            return hasDigits;
        }
        if (character < '0' || character > '9') return false;
        hasDigits = true;
        value = value * 10 + character - '0';
        if (value > maximum) return false;
    }
    return false;
}

inline bool reportInventory(Adafruit_Fingerprint& sensor, uint16_t& maximum) {
    if (sensor.getParameters() != FINGERPRINT_OK || sensor.capacity < 2 ||
        sensor.getTemplateCount() != FINGERPRINT_OK) {
        return false;
    }
    maximum = sensor.capacity - 1;
    const uint16_t expected = sensor.templateCount;
    uint16_t remaining = expected;
    String response = String("ALTA1 SLOTS ") + maximum;
    unsigned long started = millis();
    // LoadChar abre el modelo en el buffer interno del sensor, sin enviarlo por USB.
    // Un error por sí solo no demuestra que un slot esté libre. Contrasta con TempleteNum.
    for (uint32_t slot = 0; slot <= sensor.capacity && remaining > 0; ++slot) {
        if (millis() - started > 45000) return false;
        uint8_t result = sensor.loadModel(static_cast<uint16_t>(slot));
        if (result == FINGERPRINT_OK) {
            response += ' ';
            response += slot;
            --remaining;
        } else if (result != FINGERPRINT_DBRANGEFAIL) {
            return false;
        }
    }
    if (remaining != 0 || sensor.getTemplateCount() != FINGERPRINT_OK ||
        sensor.templateCount != expected) return false;
    Serial.println(response);
    return true;
}

inline void run(Adafruit_Fingerprint& sensor, bool (*capture)(uint8_t),
                bool (*waitForFinger)(bool, unsigned long), unsigned long fingerWaitMs) {
    Serial.println("ALTA1 INVENTORY");
    uint16_t maximum = 0;
    if (!reportInventory(sensor, maximum)) {
        printError("INVENTORY");
        return;
    }

    uint16_t slot = 0;
    if (!readSlot(maximum, slot)) {
        printError("SLOT");
        return;
    }
    if (slot > 0 && sensor.loadModel(slot) != FINGERPRINT_DBRANGEFAIL) {
        printError("SLOT");
        return;
    }

    Serial.println("ALTA1 FIRST");
    if (!capture(1)) {
        printError("CAPTURE");
        return;
    }
    uint8_t match = sensor.fingerSearch();
    if (match != FINGERPRINT_OK && match != FINGERPRINT_NOTFOUND) {
        printError("SEARCH");
        return;
    }
    uint16_t existing = sensor.fingerID;
    if (match == FINGERPRINT_NOTFOUND && slot == 0) {
        printError("FULL");
        return;
    }

    Serial.println("ALTA1 REMOVE");
    if (!waitForFinger(false, fingerWaitMs)) {
        printError("CAPTURE");
        return;
    }
    Serial.println("ALTA1 SECOND");
    if (!capture(2)) {
        printError("CAPTURE");
        return;
    }
    if (sensor.createModel() != FINGERPRINT_OK) {
        printError("MISMATCH");
        return;
    }
    if (match == FINGERPRINT_OK) {
        Serial.printf("ALTA1 EXISTING %u\n", static_cast<unsigned int>(existing));
        return;
    }
    if (sensor.storeModel(slot) != FINGERPRINT_OK) {
        printError("STORE");
        return;
    }
    Serial.printf("ALTA1 STORED %u\n", static_cast<unsigned int>(slot));
}

}  // namespace voterEnrollment
