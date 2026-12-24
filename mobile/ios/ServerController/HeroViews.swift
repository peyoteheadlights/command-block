import SwiftUI

/// Welcome, Can't reach and Unlock on an upright phone: the picture, the
/// big title under it, and the buttons at the bottom, in the same spots.
struct Hero<Picture: View, Under: View, Buttons: View>: View {
    let title: String
    let palette: Palette
    @ViewBuilder let picture: Picture
    @ViewBuilder let under: Under
    @ViewBuilder let buttons: Buttons

    var body: some View {
        GeometryReader { space in
            ScrollView {
                VStack(spacing: 0) {
                    VStack(spacing: 12) {
                        picture
                        Text(title)
                            .font(CbType.h1)
                            .foregroundStyle(palette.textPrimary)
                            .multilineTextAlignment(.center)
                            .frame(maxWidth: 300)
                            .accessibilityAddTraits(.isHeader)
                        under
                    }
                    .padding(.top, 70)
                    Spacer(minLength: 24)
                    VStack(spacing: 10) {
                        buttons
                    }
                    .padding(.bottom, 20)
                }
                .padding(.horizontal, 20)
                .frame(minHeight: space.size.height)
            }
        }
        .background(palette.sheet.ignoresSafeArea())
    }
}

/// The app's own icon, the same picture the Home Screen shows.
struct AppLogo: View {
    var body: some View {
        Image("Logo")
            .resizable()
            .frame(width: 112, height: 112)
            .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
            .accessibilityHidden(true)
    }
}

/// The first screen. Behind a sign-in sheet it is only drawn, so its
/// buttons are left out of reach.
struct WelcomeHero: View {
    let palette: Palette
    var onScan: () -> Void = {}
    var onType: () -> Void = {}
    var onPaste: () -> Void = {}

    @Environment(AppModel.self) private var model

    var body: some View {
        Hero(title: model.t("mobile.welcome.title"), palette: palette) {
            AppLogo()
        } under: {
            EmptyView()
        } buttons: {
            Button(action: onScan) {
                Label(model.t("mobile.welcome.scan"), systemImage: "qrcode.viewfinder")
            }
            .buttonStyle(CbButtonStyle(kind: .primary, palette: palette, big: true))
            Button(action: onType) {
                Label(model.t("mobile.welcome.type"), systemImage: "keyboard")
            }
            .buttonStyle(CbButtonStyle(kind: .plain, palette: palette, big: true))
            Button(action: onPaste) {
                Label(model.t("mobile.welcome.paste"), systemImage: "link")
                    .font(CbType.button)
                    .foregroundStyle(palette.accentInk)
                    .frame(maxWidth: .infinity, minHeight: 52)
            }
        }
    }
}
