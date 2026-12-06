// "Are you sure?" that works on the phone (Alert with buttons) and in the
// browser build used for testing (react-native-web's Alert ignores buttons).
import { Alert, Platform } from 'react-native';

export default function ask(title, message, onOk, okText = 'Yes', destructive = true) {
  if (Platform.OS === 'web') {
    if (window.confirm(`${title}\n\n${message}`)) onOk();
    return;
  }
  Alert.alert(title, message, [{ text: 'Cancel', style: 'cancel' }, { text: okText, style: destructive ? 'destructive' : 'default', onPress: onOk }]);
}
