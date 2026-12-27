import XCTest
@testable import Core

final class TopViewTests: XCTestCase {
    func testTheOpenTabIsInFrontThenTheOnesAfterItThenAround() {
        let strip: [String?] = [nil, "a", "b", "c"]
        XCTAssertEqual(TopView.order(strip, open: "b"), ["b", "c", nil, "a"])
        XCTAssertEqual(TopView.order(strip, open: nil), strip)
        XCTAssertEqual(TopView.order(strip, open: "c"), ["c", nil, "a", "b"])
    }

    func testAServerThatIsGoneLeavesTheStripAsItIs() {
        XCTAssertEqual(TopView.order([nil, "a"] as [String?], open: "removed"), [nil, "a"])
    }

    func testAPullOpensItOnlyWhenItWentFarEnough() {
        XCTAssertFalse(TopView.opens(wasOpen: false, pulled: 40, distance: 300))
        XCTAssertTrue(TopView.opens(wasOpen: false, pulled: 90, distance: 300))
        XCTAssertFalse(TopView.opens(wasOpen: false, pulled: -200, distance: 300))
    }

    func testAnOpenOneClosesOnlyWhenPushedBackFarEnough() {
        XCTAssertTrue(TopView.opens(wasOpen: true, pulled: -40, distance: 300))
        XCTAssertFalse(TopView.opens(wasOpen: true, pulled: -90, distance: 300))
        XCTAssertTrue(TopView.opens(wasOpen: true, pulled: 120, distance: 300))
    }

    func testTabsTakeThreeEvenColumnsAndStayOnTheirSheet() {
        let third = 358.0 / 3
        XCTAssertEqual(TopView.tabLeft(depth: 0, width: 358, tab: third), 0)
        XCTAssertEqual(TopView.tabLeft(depth: 1, width: 358, tab: third), third)
        XCTAssertEqual(TopView.tabLeft(depth: 2, width: 358, tab: third), 358 - third, accuracy: 0.001)
        XCTAssertEqual(TopView.tabLeft(depth: 3, width: 358, tab: third), 0)
        // A wide tab in the right column ends at the sheet's edge.
        XCTAssertEqual(TopView.tabLeft(depth: 2, width: 358, tab: 150), 208)
    }
}
