using System;
using System.Collections.Generic;
using System.Linq;

namespace Tropo.Terminal.Malysh;

/// <summary>Чистые правила снимка, без UI Automation и Windows API.</summary>
internal static class PicturePolicy
{
    internal const string TooLarge = "Окно слишком большое, уменьши его.";
    internal const string NotCaptured = "Не удалось получить снимок окна. Перейди в другое окно или измени его размер.";

    // Повторять неудачный снимок можно только после смены окна или его размеров.
    internal static bool SameWindow(View view, View? other) =>
        other != null && view.Window != IntPtr.Zero && view.Window == other.Window && view.Area == other.Area;

    static bool NeedsPicture(View view, bool forcePicture) =>
        forcePicture || view.Things.Count(t => t.Can && Permit.Pressable.Contains(t.Kind) && !string.IsNullOrWhiteSpace(t.Name) && !InTitle(t)) < 3;

    // Слабому компьютеру не нужно рисовать картинку, если нужные кнопки уже видны в списке.
    internal static bool PictureWanted(View view, bool allowPicture, bool forcePicture) =>
        allowPicture && view.Exe != "" && CanDraw(view.Area.Width, view.Area.Height) && !view.Things.Any(t => t.Password)
        && NeedsPicture(view, forcePicture);

    // Один путь для настоящего окна и проверок. Пустой результат захвата — тоже отказ.
    internal static void Capture(View view, bool allowPicture, bool forcePicture, View? failedPicture, bool whole, Func<byte[]> draw)
    {
        if (!allowPicture || view.Exe == "" || view.Things.Any(t => t.Password)) return;
        if (SameWindow(view, failedPicture)) view.PictureError = failedPicture!.PictureError;
        else if (!CanDraw(view.Area.Width, view.Area.Height))
            view.PictureError = view.Area.Width > 0 && view.Area.Height > 0 ? TooLarge : NotCaptured;
        else if (!whole) view.PictureError = NotCaptured;
        else if (PictureWanted(view, allowPicture, forcePicture))
        {
            view.Picture = draw();
            if (view.Picture.Length == 0) view.PictureError = NotCaptured;
        }
    }

    // Некоторые рисованные окна не объявляют TitleBar: узнаём и обычные названия системных кнопок.
    static readonly HashSet<string> TitleButtons = new(StringComparer.OrdinalIgnoreCase)
    {
        "Minimize", "Maximize", "Restore", "Close", "System menu", "Minimize window", "Maximize window", "Close window",
        "Свернуть", "Развернуть", "Восстановить", "Закрыть", "Системное меню", "Свернуть окно", "Развернуть окно", "Закрыть окно",
    };
    static bool InTitle(Thing thing) => thing.TitleBar || (thing.Kind is "Button" or "MenuItem" && TitleButtons.Contains(thing.Name.Trim()));

    // Один несжатый кадр не больше 4K. Огромные окна видим по списку или просим человека уменьшить окно.
    internal static bool CanDraw(int width, int height) =>
        width > 0 && height > 0 && (long)width * height <= 3840L * 2160 && width <= 7680 && height <= 7680;
}
