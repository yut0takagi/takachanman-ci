import XCTest
@testable import Calc

final class CalcTests: XCTestCase {
    func testSum() {
        XCTAssertEqual(sum(1, 2), 3)
    }
}
