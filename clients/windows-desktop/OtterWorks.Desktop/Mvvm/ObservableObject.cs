using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows.Input;

namespace OtterWorks.Desktop.Mvvm
{
    /// <summary>Base class implementing <see cref="INotifyPropertyChanged"/> for view models.</summary>
    public abstract class ObservableObject : INotifyPropertyChanged
    {
        public event PropertyChangedEventHandler PropertyChanged;

        protected bool SetProperty<T>(ref T field, T value, [CallerMemberName] string propertyName = null)
        {
            if (Equals(field, value))
            {
                return false;
            }

            field = value;
            OnPropertyChanged(propertyName);
            return true;
        }

        protected void OnPropertyChanged([CallerMemberName] string propertyName = null)
        {
            PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));

            // Commands rely on CommandManager.RequerySuggested; re-evaluate CanExecute as soon as
            // view-model state changes instead of waiting for the next input event.
            CommandManager.InvalidateRequerySuggested();
        }
    }
}
