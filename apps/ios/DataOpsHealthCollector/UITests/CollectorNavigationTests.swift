import XCTest

final class CollectorNavigationTests: XCTestCase {
  @MainActor
  func testDiscoveryModeIsIsolatedAndSurvivesRestart() {
    let app = XCUIApplication()
    app.launch()
    app.tabBars.buttons["Discovery"].tap()
    app.buttons["Enter Local Discovery"].tap()
    XCTAssertTrue(app.navigationBars["Local Discovery"].waitForExistence(timeout: 5))
    XCTAssertFalse(app.buttons["Connect Apple Health"].isEnabled)
    XCTAssertTrue(app.staticTexts["discoveryStatus"].label.contains("supported physical iPhone"))
    XCUIDevice.shared.press(.home)
    app.activate()
    XCTAssertTrue(app.buttons["Find sources"].waitForExistence(timeout: 5))
    XCTAssertFalse(app.buttons["Find sources"].isEnabled)
    XCTAssertFalse(app.tabBars.buttons["Sync"].exists)
    app.terminate()
    app.launch()
    XCTAssertTrue(app.navigationBars["Local Discovery"].waitForExistence(timeout: 5))
    XCTAssertFalse(app.tabBars.buttons["Sync"].exists)
    app.buttons["Exit Discovery"].tap()
    XCTAssertTrue(app.staticTexts["SYNTHETIC DEMO DATA"].waitForExistence(timeout: 5))
  }

  @MainActor
  func testSyntheticScreensAndDisabledHealthKit() {
    let app = XCUIApplication()
    app.launch()
    XCTAssertTrue(app.staticTexts["SYNTHETIC DEMO DATA"].waitForExistence(timeout: 10))
    attach("Overview", app)

    app.tabBars.buttons["Sync"].tap()
    XCTAssertTrue(app.navigationBars["Synchronization"].exists)
    XCTAssertFalse(app.buttons["Synchronize now"].isEnabled)
    XCTAssertTrue(app.staticTexts["Enroll this device before collecting synthetic records."].exists)
    attach("Synchronization", app)

    app.tabBars.buttons["Activity"].tap()
    XCTAssertTrue(app.navigationBars["Activity"].waitForExistence(timeout: 5))
    attach("Activity", app)

    app.tabBars.buttons["Settings"].tap()
    XCTAssertTrue(app.navigationBars["Settings"].exists)
    let automatic = app.switches["automaticSyncToggle"]
    XCTAssertTrue(automatic.waitForExistence(timeout: 5))
    XCTAssertTrue(automatic.isHittable)
    let originalValue = automatic.value as? String ?? "0"
    let switchControl = automatic.switches.firstMatch
    if switchControl.exists { switchControl.tap() } else { automatic.tap() }
    let updated = NSPredicate(format: "value != %@", originalValue)
    XCTAssertEqual(
      XCTWaiter.wait(
        for: [
          XCTNSPredicateExpectation(
            predicate: updated, object: automatic)
        ], timeout: 3), .completed)
    if switchControl.exists { switchControl.tap() } else { automatic.tap() }
    let restored = NSPredicate(format: "value == %@", originalValue)
    XCTAssertEqual(
      XCTWaiter.wait(
        for: [
          XCTNSPredicateExpectation(
            predicate: restored, object: automatic)
        ], timeout: 3), .completed)
    app.swipeUp()
    let healthKit = app.switches["realHealthKitToggle"]
    XCTAssertTrue(healthKit.waitForExistence(timeout: 5))
    XCTAssertFalse(healthKit.isEnabled)
    attach("Settings", app)
  }

  @MainActor
  private func attach(_ name: String, _ app: XCUIApplication) {
    let attachment = XCTAttachment(screenshot: app.screenshot())
    attachment.name = name
    attachment.lifetime = .keepAlways
    add(attachment)
  }
}
